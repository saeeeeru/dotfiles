#!/bin/sh
# Print the agent-board preview of a Claude Code session: last report, timeline, and facts.
# Usage: timeline.sh <session_id> [pane_id]. The pane finds the agent in herdr when the session id is empty.
# The transcript is streamed through one jq reduce instead of slurped, since transcripts reach 100 MB.

herdr="${HERDR_BIN_PATH:-herdr}"
plugin_dir=$(cd "$(dirname "$0")" && pwd)
session_id="$1"
pane_id="$2"
case "$session_id" in
  *[!A-Za-z0-9-]*) session_id='' ;;
esac

eval "$(
  "$herdr" api snapshot 2>/dev/null | jq -r -L "$plugin_dir" --arg session "$session_id" --arg pane "$pane_id" '
    include "agents";
    .result.snapshot
    | workspace_labels as $ws
    | first(.agents[] | select(.pane_id == $pane or ($session != "" and .agent_session.value == $session)))
    | group as $group
    | @sh "header=\("\($group.label | paint($group.color))  \($ws[.workspace_id] // .workspace_id)  \(title)") status=\(.agent_status) cwd=\(.foreground_cwd // .cwd // "") agent_session=\(.agent_session.value // "")"'
)"
case "$agent_session" in
  *[!A-Za-z0-9-]*) ;;
  *) session_id="${session_id:-$agent_session}" ;;
esac

branch=''
[ -n "$cwd" ] && [ -d "$cwd" ] && branch=$(git -C "$cwd" branch --show-current 2>/dev/null)
transcript=''
[ -n "$session_id" ] && transcript=$(ls "$HOME"/.claude/projects/*/"$session_id".jsonl 2>/dev/null | head -n 1)
updated=null
[ -n "$transcript" ] && updated=$(date -r "$transcript" +%s)

jq -n -r -L "$plugin_dir" \
  --arg header "${header:-not running in herdr}" --arg status "${status:--}" --arg cwd "${cwd:--}" \
  --arg branch "${branch:--}" --argjson updated "$updated" \
  --argjson now "$(date +%s)" --arg today "$(date +%Y-%m-%d)" '
  include "agents";
  def clip($n): if length > $n then .[:$n - 1] + "…" else . end;
  def first_line: [splits("\n") | select(test("\\S"))] | first // "";
  def tag($name): (capture("<\($name)>(?<v>[^<]*)</\($name)>").v) // "";
  def text_of: if type == "array" then map(select(.type == "text") | .text) | join("\n") else . // "" end;
  def tool_uses: .message.content | arrays | .[] | select(.type == "tool_use");
  def local_time: sub("\\.[0-9]+Z$"; "Z") | fromdate | strflocaltime("%Y-%m-%d %H:%M")
    | if startswith($today) then .[11:] else .[5:] | sub("-"; "/") end;

  def markers: {
    prompt: {mark: "●", color: "36"},
    report: {mark: "◆", color: "33"},
    notify: {mark: "✓", color: "32"},
    peer: {mark: "←", color: "35"},
    spawn: {mark: "○", color: "34"},
    ask: {mark: "?", color: "38;5;208"},
    pr: {mark: "⇡", color: "32"},
    compact: {mark: "·", color: "90"}
  };

  def user_event($pr_calls):
    if .origin.kind == "human" then
      .message.content | text_of
      | {kind: "prompt", text: (if test("<command-name>") then tag("command-name") else . end)}
    elif .origin.kind == "task-notification" then
      .message.content | text_of
      | {kind: "notify", text: "\(if tag("status") == "completed" then "Done" else tag("status") end): \(tag("summary"))"}
    elif .origin.kind == "peer" then
      {kind: "peer", text: "From \(.origin.name // .origin.from)"}
    else
      .message.content | arrays | .[]
      | select(.type == "tool_result" and $pr_calls[.tool_use_id])
      | .content | text_of
      | capture("https://github.com/[^/]+/(?<repo>[^/\\s]+)/pull/(?<n>[0-9]+)")
      | {kind: "pr", text: "PR \(.repo)#\(.n) opened", pr: "\(.repo)#\(.n)"}
    end;

  def assistant_event:
    tool_uses
    | if .name == "Agent" or .name == "Task" then
        {kind: "spawn", text: "Spawn \(.input.subagent_type // "agent"): \(.input.description // "")"}
      elif .name == "AskUserQuestion" then
        {kind: "ask", text: "Asked you: \(.input.questions[0].question // "")"}
      else empty end;

  def system_event:
    if .subtype == "away_summary" then
      {kind: "report", text: (.content | text_of | sub("\\s*\\([^()]*recaps in /config\\)$"; ""))}
    elif .subtype == "compact_boundary" then
      {kind: "compact", text: "Context compacted"}
    else empty end;

  def events($pr_calls):
    .timestamp as $ts
    | select($ts)
    | if .type == "user" then user_event($pr_calls)
      elif .type == "assistant" then assistant_event
      elif .type == "system" then system_event
      else empty end
    | .ts = $ts;

  def pr_calls:
    [select(.type == "assistant") | tool_uses
     | select(.name == "Bash" and ((.input.command // "") | contains("gh pr create")))
     | {key: .id, value: true}]
    | from_entries;

  (reduce inputs as $line ({events: [], pr_calls: {}};
     .pr_calls as $pr_calls
     | .events += [$line | events($pr_calls)]
     | .pr_calls += ($line | pr_calls))
   | .events | sort_by(.ts)) as $events
  | ($events | map(select(.kind == "report")) | last) as $report
  | ($events | reverse | .[:40] | map(.time = (.ts | local_time))) as $shown
  | ($shown | map(.time | length) | max // 0) as $time_width
  | $header,
    "",
    if $updated == null then "No Claude Code transcript", ""
    else
      (if $report then "LAST REPORT · \($report.ts | local_time)", $report.text, "" else empty end),
      "TIMELINE",
      ($shown[]
       | markers[.kind] as $m
       | "\(.time + " " * ($time_width - (.time | length)))  \($m.mark | paint($m.color)) \(.text | first_line | clip(100))"),
      (if ($events | length) > 40 then "… \(($events | length) - 40) more" else empty end),
      ""
    end,
    "FACTS",
    "Status     \($status)",
    "Cwd        \($cwd)",
    "Branch     \($branch)",
    "PRs        \([$events[] | .pr // empty] | unique | join(", ") | if . == "" then "-" else . end)",
    if $updated == null then "Transcript -" else "Transcript updated \($now - $updated | ago) ago" end
' "${transcript:-/dev/null}"
