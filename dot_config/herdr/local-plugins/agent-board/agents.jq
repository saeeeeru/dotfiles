# Statuses missing from the table (done, unknown) show and sort as idle.
def status_groups: {
  blocked: {rank: 0, label: "NEEDS YOU", color: "38;5;208"},
  working: {rank: 1, label: "WORKING", color: "34"},
  idle: {rank: 2, label: "IDLE", color: "90"}
};

def group: status_groups[.agent_status] // status_groups.idle;

def title: [.terminal_title_stripped, .tokens.session] | map(select(. != null and . != "")) | first // "";

def workspace_labels: [.workspaces[] | {(.workspace_id): .label}] | add;

def paint($color): "\u001b[\($color)m\(.)\u001b[0m";

def ago: if . < 3600 then "\(. / 60 | floor)m" elif . < 86400 then "\(. / 3600 | floor)h" else "\(. / 86400 | floor)d" end;
