#!/bin/sh
# Board of Claude Code agents grouped NEEDS YOU / WORKING / IDLE; enter focuses the agent's tab.
# Within a group, the agent whose transcript changed most recently comes first, and the age column
# is the time since that change. The preview shows the highlighted agent's timeline.
# `board.sh --rows` prints the rows (tab_id, pane_id, session_id, visible columns as TSV) and exits.
# Visible columns are space-padded into one field, since fzf expands tabs to tab stops.
# The title comes before the dimmed workspace label so a long repository name never hides it
# when the preview takes most of the popup width.
# Search is off until "/" is pressed; until then typed characters are discarded and j/k move.
# The list runs with the ASCII input source so j/k reach fzf while an IME is active; search and
# exit restore the input source that was selected when the popup opened.

herdr="${HERDR_BIN_PATH:-herdr}"
plugin_dir=$(cd "$(dirname "$0")" && pwd)

rows() {
  snapshot=$("$herdr" api snapshot)
  mtimes=$(
    printf '%s' "$snapshot" | jq -r '.result.snapshot.agents[].agent_session.value // empty' |
      while read -r session_id; do
        case "$session_id" in (*[!A-Za-z0-9-]*) continue ;; esac
        for transcript in "$HOME"/.claude/projects/*/"$session_id".jsonl; do
          [ -f "$transcript" ] && printf '%s %s\n' "$session_id" "$(date -r "$transcript" +%s)"
          break
        done
      done
  )
  printf '%s' "$snapshot" | jq -r -L "$plugin_dir" --arg mtimes "$mtimes" --argjson now "$(date +%s)" '
    include "agents";
    ([$mtimes | splits("\n") | select(. != "") | split(" ") | {(.[0]): (.[1] | tonumber)}] | add // {}) as $mtime
    | .result.snapshot
    | workspace_labels as $ws
    | [.agents[]
       | select(.agent == "claude")
       | (.agent_session.value // "") as $session
       | group as $group
       | {tab: .tab_id, pane: .pane_id, session: $session, rank: $group.rank, color: $group.color,
          mtime: $mtime[$session],
          cols: [$group.label,
                 (if $mtime[$session] then $now - $mtime[$session] | ago else "-" end),
                 title,
                 ($ws[.workspace_id] // .workspace_id)]}]
    | sort_by(.rank, -(.mtime // 0))
    | (map(.cols[:2] | map(length)) | transpose | map(max)) as $w
    | .[]
    | .color as $color
    | [range(0; 2) as $i | .cols[$i] + " " * ($w[$i] - (.cols[$i] | length))] as $padded
    | [.tab, .pane, .session, ([($padded[0] | paint($color)), $padded[1], .cols[2], (.cols[3] | paint("90"))] | join("  "))]
    | @tsv'
}

if [ "$1" = --rows ]; then
  rows
  exit
fi

ascii_source='com.apple.keylayout.ABC'
if command -v macism >/dev/null 2>&1; then
  original_source=$(macism)
  to_ascii="macism $ascii_source"
  to_original="macism $original_source"
  trap '$to_original' EXIT
  $to_ascii
else
  to_ascii=true
  to_original=true
fi
list_prompt='/ to search > '
search_prompt='search > '
list_help='j/k move · J/K scroll timeline · enter focus · / search · q/esc close'
search_help='type to filter · shift-↑/↓ scroll timeline · enter focus · esc back to list'
list_keys='j,k,J,K,q,/,change'

tab_id=$(
  rows |
    fzf --ansi --delimiter '\t' --with-nth 4 --no-sort --reverse \
      --disabled --prompt "$list_prompt" --footer "$list_help" \
      --preview "/bin/sh '$plugin_dir/timeline.sh' {3} {2}" --preview-window 'right,60%,wrap' \
      --bind 'j:down,k:up,q:abort,change:clear-query' \
      --bind 'J:preview-down+preview-down+preview-down,K:preview-up+preview-up+preview-up' \
      --bind "/:enable-search+unbind($list_keys)+change-prompt($search_prompt)+change-footer($search_help)+execute-silent($to_original)" \
      --bind "esc:transform:[ \"\$FZF_PROMPT\" = '$search_prompt' ] && echo 'disable-search+clear-query+rebind($list_keys)+change-prompt($list_prompt)+change-footer($list_help)+execute-silent($to_ascii)' || echo abort" |
    cut -f1
)

[ -n "$tab_id" ] && "$herdr" tab focus "$tab_id"
