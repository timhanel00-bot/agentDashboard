# Security

agentDashboard runs coding agents that execute commands. It is built for one user on one
machine: the server binds to 127.0.0.1 and has no login. Do not expose it on a network.

Agents run in terok task containers; the dashboard's own credentials (API keys, the computeMCP
operator token) never reach them, and its file policy keeps agents away from credential stores
and its own state. The tests in `tests/vendors` and `tests/files` check these rules.

The dashboard never opens private keys or writes to `~/.ssh`. It reads host names from your SSH
configuration only when you ask for suggestions. With the optional compute bridge, the computeMCP gateway on
this machine uses your SSH setup to log in to the hosts of the bridges you open; see
[docs/compute-bridge.md](docs/compute-bridge.md).

Please report a vulnerability privately through GitHub's "Report a vulnerability" (Security
tab of the repository), not in a public issue.
