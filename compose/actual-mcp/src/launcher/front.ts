/**
 * Bearer-token front for one launcher. Entry point of the `actual-mcp-*-share` services:
 * a request needs `Authorization: Bearer <token>`, where the token is the content of
 * `--token-file`; everything else goes to `--upstream` unchanged, except that the
 * Authorization header stays behind. The upstream (the launcher on the internal network)
 * serves /<slug>/mcp and answers 404 for any other path.
 */
import { timingSafeEqual } from 'node:crypto';
import fs from 'node:fs';
import http from 'node:http';
import { pathToFileURL } from 'node:url';
import { parseArgs } from 'node:util';
import { forward, sendText } from './proxy.js';

const DEFAULT_PORT = 3000;

/** A startup problem; the message is safe to print (it never holds the token). */
export class FrontError extends Error {}

/** The token in `file`, less one trailing newline. Fails when the file is missing or empty. */
export function readToken(file: string): string {
  let text: string;
  try {
    text = fs.readFileSync(file, 'utf8');
  } catch (err) {
    throw new FrontError(`cannot read token file ${file}: ${(err as NodeJS.ErrnoException).code ?? 'error'}`);
  }
  const token = text.replace(/\r?\n$/, '');
  if (!token.trim()) throw new FrontError(`token file ${file} is empty`);
  return token;
}

/**
 * True when the header is `Bearer <token>`. The scheme name is case-insensitive
 * (RFC 6750); the token must match exactly. Compares in constant time.
 */
export function bearerMatches(header: string | undefined, token: string): boolean {
  const prefix = 'Bearer ';
  if (header === undefined || header.slice(0, prefix.length).toLowerCase() !== 'bearer ') return false;
  const given = Buffer.from(header.slice(prefix.length));
  const expected = Buffer.from(token);
  // Reason: timingSafeEqual throws on unequal lengths, so a length mismatch is a plain reject.
  return given.length === expected.length && timingSafeEqual(given, expected);
}

export function createFront(upstream: URL, token: string): http.Server {
  const port = Number(upstream.port) || (upstream.protocol === 'https:' ? 443 : 80);
  return http.createServer((req, res) => {
    if (!bearerMatches(req.headers.authorization, token)) {
      res.setHeader('www-authenticate', 'Bearer');
      sendText(res, 401, 'Unauthorized');
      return;
    }
    delete req.headers.authorization;
    forward(req, res, { host: upstream.hostname, port, path: req.url ?? '/' });
  });
}

/** Reads the arguments and the token file, then starts listening. Throws FrontError. */
export function startFront(argv: string[], log: (line: string) => void): http.Server {
  const { values } = parseArgs({
    args: argv,
    options: {
      upstream: { type: 'string' },
      'token-file': { type: 'string' },
      port: { type: 'string', default: String(DEFAULT_PORT) },
    },
    strict: false,
  });
  const upstreamArg = values.upstream;
  const tokenFile = values['token-file'];
  if (typeof upstreamArg !== 'string' || typeof tokenFile !== 'string') {
    throw new FrontError('usage: front.js --upstream <url> --token-file <path> [--port <n>]');
  }
  let upstream: URL;
  try {
    upstream = new URL(upstreamArg);
  } catch {
    throw new FrontError(`--upstream is not a URL: ${upstreamArg}`);
  }
  if (upstream.protocol !== 'http:' && upstream.protocol !== 'https:') {
    throw new FrontError(`--upstream must be http or https: ${upstreamArg}`);
  }
  const port = Number(values.port);
  if (!Number.isInteger(port) || port < 0 || port > 65535)
    throw new FrontError(`--port is not a port: ${String(values.port)}`);

  const server = createFront(upstream, readToken(tokenFile));
  server.listen(port, () => log(`actual-mcp front listening on port ${port}, forwarding to ${upstream.origin}`));
  return server;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const log = (line: string): void => {
    process.stderr.write(`${line}\n`);
  };
  try {
    const server = startFront(process.argv.slice(2), log);
    const stop = (): void => {
      server.close(() => process.exit(0));
      server.closeAllConnections();
    };
    process.on('SIGTERM', stop);
    process.on('SIGINT', stop);
  } catch (err) {
    if (!(err instanceof FrontError)) throw err;
    log(`actual-mcp front: ${err.message}`);
    process.exit(1);
  }
}
