#!/bin/sh
# SessionStart hook: put the private progress log back into context.
file="$CLAUDE_PROJECT_DIR/PROGRESS.md"
[ -f "$file" ] && cat "$file"
exit 0
