# Security

agentDashboard runs coding agents that execute commands. It is built for one user on one
machine: the server binds to 127.0.0.1 and has no login. Do not expose it on a network.

Agents run in terok task containers; the dashboard's own credentials (API keys, the computeMCP
operator token) never reach them, and its file policy keeps agents away from credential stores
and its own state. The tests in `tests/vendors` and `tests/files` check these rules.

Please report a vulnerability privately through GitHub's "Report a vulnerability" (Security
tab of the repository), not in a public issue.
