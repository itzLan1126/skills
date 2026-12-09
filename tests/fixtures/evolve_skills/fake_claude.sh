#!/bin/sh
# Fake `claude -p QUERY --output-format stream-json --verbose ...` for verify.py trigger tests.
ls .claude/commands >> "$FAKE_CLAUDE_LOG"
echo "$*" >> "$FAKE_CLAUDE_LOG.args"
case "$FAKE_CLAUDE_MODE" in
  hang)
    echo '{"type":"system","subtype":"init"}'
    exec sleep 30 ;;
  fail) echo 'not logged in' >&2; exit 1 ;;
  garbage) echo 'Welcome!'; exit 0 ;;
  hit)
    name=$(ls .claude/commands | head -n 1 | sed 's/\.md$//')
    echo '{"type":"system","subtype":"init"}'
    echo "{\"type\":\"assistant\",\"message\":{\"content\":[{\"type\":\"tool_use\",\"name\":\"Skill\",\"input\":{\"skill\":\"$name\"}}]}}"
    exec sleep 30 ;;
  *)
    echo '{"type":"assistant","message":{"content":[{"type":"tool_use","name":"Skill","input":{"skill":"other"}}]}}'
    echo '{"type":"result","result":"done"}' ;;
esac
