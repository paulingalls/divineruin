Bump: patch

Worktree sweeps skip Docker resources that disappear during enumeration and continue cleaning up stale checkouts. Present resources with unreadable ownership still halt the sweep before deletion.

Release steps: none.
