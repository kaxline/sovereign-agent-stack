import fs from 'node:fs';
import http from 'node:http';
import type { AddressInfo } from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { createFront, FrontError, readToken, startFront } from './front.js';

const servers: http.Server[] = [];
let dir: string;

async function listen(server: http.Server): Promise<number> {
  servers.push(server);
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  return (server.address() as AddressInfo).port;
}

/** An upstream that reports what it received and sets a session id on the way back. */
function echoUpstream(): http.Server {
  return http.createServer((req, res) => {
    let body = '';
    req.on('data', (chunk) => (body += chunk));
    req.on('end', () => {
      res.writeHead(200, { 'content-type': 'application/json', 'mcp-session-id': 'sess-from-upstream' });
      res.end(JSON.stringify({ url: req.url, method: req.method, body, headers: req.headers }));
    });
  });
}

async function front(token = 'tok-123'): Promise<string> {
  const upstreamPort = await listen(echoUpstream());
  const port = await listen(createFront(new URL(`http://127.0.0.1:${upstreamPort}`), token));
  return `http://127.0.0.1:${port}`;
}

beforeEach(() => {
  dir = fs.mkdtempSync(path.join(os.tmpdir(), 'front-test-'));
});

afterEach(async () => {
  fs.rmSync(dir, { recursive: true, force: true });
  for (const server of servers.splice(0)) {
    server.closeAllConnections();
    await new Promise<void>((resolve) => server.close(() => resolve()));
  }
});

describe('createFront', () => {
  it('answers 401 without a token, with a wrong token and with another scheme', async () => {
    const base = await front();

    for (const headers of [
      {},
      { authorization: 'Bearer wrong' },
      { authorization: 'Bearer tok-1234' },
      { authorization: 'Basic tok-123' },
      { authorization: 'tok-123' },
    ]) {
      const res = await fetch(`${base}/a/mcp`, { method: 'POST', headers, body: '{}' });
      expect(res.status).toBe(401);
      expect(res.headers.get('www-authenticate')).toBe('Bearer');
      expect(await res.json()).toEqual({ error: 'Unauthorized' });
    }
  });

  it('accepts the Bearer scheme in any case but the token only exactly', async () => {
    const base = await front();

    for (const authorization of ['bearer tok-123', 'BEARER tok-123', 'BeArEr tok-123']) {
      expect((await fetch(`${base}/a/mcp`, { headers: { authorization } })).status).toBe(200);
    }
    for (const authorization of ['bearer TOK-123', 'bearer', 'bearertok-123', 'bearer  tok-123']) {
      expect((await fetch(`${base}/a/mcp`, { headers: { authorization } })).status).toBe(401);
    }
  });

  it('forwards method, path, query and body with the right token', async () => {
    const base = await front();

    const res = await fetch(`${base}/home/mcp?x=1`, {
      method: 'POST',
      headers: { authorization: 'Bearer tok-123', 'content-type': 'application/json' },
      body: '{"hi":1}',
    });

    expect(res.status).toBe(200);
    expect(await res.json()).toMatchObject({ url: '/home/mcp?x=1', method: 'POST', body: '{"hi":1}' });
  });

  it('does not send the Authorization header upstream', async () => {
    const base = await front();

    const res = await fetch(`${base}/a/mcp`, { headers: { authorization: 'Bearer tok-123', 'x-other': 'kept' } });

    const seen = (await res.json()) as { headers: Record<string, string> };
    expect(seen.headers.authorization).toBeUndefined();
    expect(seen.headers['x-other']).toBe('kept');
  });

  it('passes Mcp-Session-Id both ways', async () => {
    const base = await front();

    const res = await fetch(`${base}/a/mcp`, {
      headers: { authorization: 'Bearer tok-123', 'mcp-session-id': 'sess-from-client' },
    });

    expect(res.headers.get('mcp-session-id')).toBe('sess-from-upstream');
    expect(((await res.json()) as { headers: Record<string, string> }).headers['mcp-session-id']).toBe(
      'sess-from-client'
    );
  });

  it('passes GET and DELETE and any path', async () => {
    const base = await front();
    const headers = { authorization: 'Bearer tok-123' };

    for (const method of ['GET', 'DELETE']) {
      const res = await fetch(`${base}/a/mcp`, { method, headers });
      expect(await res.json()).toMatchObject({ method, url: '/a/mcp' });
    }
    expect(await (await fetch(`${base}/anything/else`, { headers })).json()).toMatchObject({ url: '/anything/else' });
  });

  it('answers 502 when the upstream is down', async () => {
    const dead = await listen(echoUpstream());
    await new Promise<void>((resolve) => servers.pop()!.close(() => resolve()));
    const port = await listen(createFront(new URL(`http://127.0.0.1:${dead}`), 'tok'));

    const res = await fetch(`http://127.0.0.1:${port}/a/mcp`, { headers: { authorization: 'Bearer tok' } });

    expect(res.status).toBe(502);
  });
});

describe('readToken', () => {
  it('drops one trailing newline', () => {
    const file = path.join(dir, 'token');
    fs.writeFileSync(file, 'abc\n');
    expect(readToken(file)).toBe('abc');
  });

  it('fails on a missing or empty file', () => {
    expect(() => readToken(path.join(dir, 'absent'))).toThrow(FrontError);
    const empty = path.join(dir, 'empty');
    fs.writeFileSync(empty, '\n');
    expect(() => readToken(empty)).toThrow(/empty/);
  });
});

describe('startFront', () => {
  it('fails to start when the token file is missing', () => {
    expect(() =>
      startFront(['--upstream', 'http://x:3000', '--token-file', path.join(dir, 'absent'), '--port', '0'], () => {})
    ).toThrow(/cannot read token file .*ENOENT/);
  });

  it('fails without --upstream or --token-file', () => {
    expect(() => startFront(['--token-file', path.join(dir, 't')], () => {})).toThrow(/usage/);
  });

  it('listens and checks the token from the file', async () => {
    const upstreamPort = await listen(echoUpstream());
    const file = path.join(dir, 'token');
    fs.writeFileSync(file, 'from-file\n');

    const server = startFront(
      ['--upstream', `http://127.0.0.1:${upstreamPort}`, '--token-file', file, '--port', '0'],
      () => {}
    );
    servers.push(server);
    await new Promise<void>((resolve) => server.once('listening', resolve));
    const base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;

    expect((await fetch(`${base}/a/mcp`)).status).toBe(401);
    expect((await fetch(`${base}/a/mcp`, { headers: { authorization: 'Bearer from-file' } })).status).toBe(200);
  });
});
