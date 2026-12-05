# Contracts

Each page here describes one category of the stack: the interface a replacement has to provide,
then the implementation the stack ships.

| Page | Category | Seam |
|---|---|---|
| [models](models.md) | Model gateway | HTTP, OpenAI-compatible |
| [tools](tools.md) | MCP add-ons, the add-on manifest and the instance store | MCP, files |
| [agent](agent.md) | Agent runtime requirements, and how Hermes meets them | add-on plans, chat API |
| [credentials](credentials.md) | Agent logins through the credential broker | HTTP |
| [secrets](secrets.md) | Service configuration secrets | files |
| [storage](storage.md) | The data root, shared databases and add-on stores | files, Postgres, Neo4j |
| [search](search.md) | Web search | HTTP, MCP |
| [browser](browser.md) | The browser the agent drives, and how the credential backend reaches it | CDP over WebSocket |
| [upstreams](upstreams.md) | Every fork, vendored copy and overlay, with its pin and filing status | — |

Messaging channels are still Hermes-specific, and so is the dashboard WebSocket Boundary uses as
its client API. The opt-in `client-gateway` service serves ACP v1, an agent-neutral client API, in
front of it. The browser is Hermes-specific too, unless a profile uses the opt-in `web-browser`
service or another provider; the [agent](agent.md) page lists where.
