# MR steward: an hourly Hermes cron job that turns GitLab review activity into
# Kanban cards (feedback rounds on Nick's MRs, reviews of MRs assigned to him).
#
# The check is a script-only job (no model runs unless it creates or releases a
# card). Hermes only runs cron scripts that live under ~/.hermes/scripts, so the
# tested package is copied there on activation rather than symlinked. The worker
# instructions are the `mr-steward` skill, installed by skills.nix.

{ config, lib, pkgs, ... }:

let
  # The one place to change how often the check runs (cron expression or e.g. "every 4h").
  schedule = "0 8-18 * * 1-5";
  enabled = true;

  settings = {
    gitlab_user = "NSag8862";
    glab = "${pkgs.glab}/bin/glab";
    default = { board = "default"; implementer = "work-implementer"; reviewer = "work-reviewer"; };
    # Jira project key -> board (and optional implementer/reviewer overrides).
    jira_projects = {
      TAK = { board = "takeoff"; };
    };
    # MRs the check leaves alone (handled some other way).
    ignore = [ "beacon-ecm/qxo-monorepo!10916" ];
    # GitLab repo -> board -> Hermes project whose primary checkout hosts card worktrees.
    repos = {
      "beacon-ecm/qxo-monorepo" = { takeoff = "takeoff"; };
    };
  };

  settingsFile = pkgs.writeText "mr-steward-settings.json" (builtins.toJSON settings);

  # The tests run as part of the build; a failing test fails the switch.
  package = pkgs.runCommand "mr-steward" { nativeBuildInputs = [ pkgs.python3 ]; } ''
    cp -R ${./config/mr-steward} src
    chmod -R u+w src
    (cd src && python3 -m unittest discover -s tests)
    mkdir -p $out
    cp -R src/mr_steward src/mr-steward-check.py $out/
    find $out -name __pycache__ -prune -exec rm -r {} +
  '';
in
{
  home.activation.mrSteward = lib.hm.dag.entryAfter [ "writeBoundary" "aiAgents" ] ''
    hermes="$HOME/.hermes/hermes-agent/.hermes/bin/hermes"
    if [ -x "$hermes" ]; then
      dest="$HOME/.hermes/scripts"
      mkdir -p "$dest"
      if [ -d "$dest/mr_steward" ]; then chmod -R u+w "$dest/mr_steward"; rm -r "$dest/mr_steward"; fi
      cp -R ${package}/mr_steward "$dest/mr_steward"
      chmod -R u+w "$dest/mr_steward"
      install -m 0644 ${package}/mr-steward-check.py "$dest/mr-steward-check.py"
      install -m 0644 ${settingsFile} "$dest/mr_steward/settings.json"

      # The job is a convenience; a failure here must never fail the switch.
      # Called from `if`, so set -e is off inside: every step returns 1 itself.
      syncMrStewardJob() {
        jobs="$HOME/.hermes/cron/jobs.json"
        lookup() { [ -f "$jobs" ] && ${pkgs.jq}/bin/jq -r --arg id "''${2:-}" "$1" "$jobs" 2>/dev/null | head -n 1 || true; }
        id=$(lookup '.jobs[]? | select(.name == "mr-steward") | .id')
        if [ -z "$id" ]; then
          "$hermes" cron create ${lib.escapeShellArg schedule} --name mr-steward \
            --script mr-steward-check.py --no-agent --deliver local >/dev/null || return 1
          id=$(lookup '.jobs[]? | select(.name == "mr-steward") | .id')
          [ -n "$id" ] || return 1
        elif [ "$(lookup '.jobs[] | select(.id == $id) | .schedule.expr' "$id")" != ${lib.escapeShellArg schedule} ] \
          && [ "$(lookup '.jobs[] | select(.id == $id) | .schedule.display' "$id")" != ${lib.escapeShellArg schedule} ]; then
          "$hermes" cron edit "$id" --schedule ${lib.escapeShellArg schedule} >/dev/null || return 1
        fi
        enabledNow=$(lookup '.jobs[] | select(.id == $id) | .enabled' "$id")
        ${if enabled then ''
          [ "$enabledNow" = true ] || "$hermes" cron resume "$id" >/dev/null || return 1
        '' else ''
          [ "$enabledNow" = false ] || "$hermes" cron pause "$id" >/dev/null || return 1
        ''}
      }
      if ! syncMrStewardJob; then
        echo "mr-steward: could not create or update the cron job; check 'hermes cron list'" >&2
      fi
    fi
  '';
}
