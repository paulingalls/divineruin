Bump: patch

Worktree sweeps remove proof stacks left by stale checkouts and report any Docker resources that survive cleanup. Proof stack stop attempts both containers and keeps its state file when removal fails so cleanup can be retried.

Release steps: none.
