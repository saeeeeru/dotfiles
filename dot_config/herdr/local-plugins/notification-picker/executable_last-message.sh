#!/bin/sh
# Print the last assistant text of a Claude Code session.
# Only the transcript tail is read; a final turn longer than that shows an earlier message.

session_id="$1"
case "$session_id" in
  '' | *[!A-Za-z0-9-]*) echo '(no transcript)'; exit 0 ;;
esac
transcript=$(ls "$HOME"/.claude/projects/*/"$session_id".jsonl 2>/dev/null | head -n 1)
if [ -z "$transcript" ]; then
  echo '(no transcript)'
  exit 0
fi

tail -n 300 "$transcript" | jq -rs '
  [.[]
   | select(.type == "assistant")
   | [.message.content[]? | select(.type == "text") | .text]
   | join("\n")
   | select(. != "")]
  | last // "(no message)"' | tr -d '\000-\010\013-\037\177'
