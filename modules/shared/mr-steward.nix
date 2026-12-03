# MR steward: a Hermes cron job that turns GitLab review activity into Kanban
# cards (feedback rounds on Nick's MRs, reviews of MRs assigned to him).
#
# The check is a script-only job (no model runs unless it creates or releases a
# card). Hermes only runs cron scripts that live under ~/.hermes/scripts, so the
# tested package is copied there on activation rather than symlinked. The worker
# instructions are the `mr-steward` skill, installed by skills.nix. A round
# card's reviewer runs mr-steward-publish.py to post its reply plan.
#
# Activation installs the script only. The cron job itself is created by hand on
# the machines that should run it, and lives in ~/.hermes/cron/jobs.json, which
# a switch never touches:
#
#   hermes cron create "0 8-18 * * 1-5" --name mr-steward \
#     --script mr-steward-check.py --no-agent --deliver local
#
# The schedule's five fields are minute, hour, day of month, month, day of week:
#   0     at minute 0, the top of the hour
#   8-18  hours 8 through 18, so 8:00 to 18:00 local time
#   *     any day of the month
#   *     any month
#   1-5   Monday through Friday
# That is 11 runs a weekday (8:00, 9:00, ... 18:00) and none on weekends.
# Change it later with `hermes cron edit <id> --schedule "<expr>"`; `hermes cron
# list` shows the id and next run. `--no-agent` runs only the script with no
# model, and `--deliver local` keeps its output on this machine instead of
# sending it to a chat.

{ config, lib, pkgs, ... }:

let
  settings = {
    gitlab_user = "NSag8862";
    glab = "${pkgs.glab}/bin/glab";
    # Removes finished cards' `mr-steward/*` branches and worktrees.
    git = "${pkgs.git}/bin/git";
    # Posts the "MR ready for your review" notification; clicking it opens the MR.
    # macOS blocks it until it is allowed under System Settings > Notifications;
    # until then the check falls back to AppleScript's notification.
    terminal_notifier = "${pkgs.terminal-notifier}/bin/terminal-notifier";
    default = { board = "default"; implementer = "work-implementer"; reviewer = "work-reviewer"; };
    # Jira project key -> board (and optional implementer/reviewer overrides).
    jira_projects = {
      # team: asked to review first on every MR in the project.
      TAK = { board = "takeoff"; team = [ "maxvujovic" "jcrosetto" ]; };
    };
    # Code-owner section -> who to ask when the project team doesn't own it.
    # Empty sections are settled by asking Nick on a blocked card.
    path_reviewers = { };
    # Repo -> generated files a sync card may regenerate on a conflict.
    generated = { };
    # MRs the check leaves alone (handled some other way).
    ignore = [ "beacon-ecm/qxo-monorepo!10916" ];
    # GitLab repo -> board -> Hermes project whose primary checkout hosts card worktrees.
    repos = {
      "beacon-ecm/qxo-monorepo" = { takeoff = "takeoff"; };
    };
  };

  settingsFile = pkgs.writeText "mr-steward-settings.json" (builtins.toJSON settings);

  # The tests run as part of the build; a failing test fails the switch.
  package = pkgs.runCommand "mr-steward" { nativeBuildInputs = [ pkgs.python3 pkgs.git ]; } ''
    cp -R ${./config/mr-steward} src
    chmod -R u+w src
    (cd src && python3 -m unittest discover -s tests)
    mkdir -p $out
    cp -R src/mr_steward src/mr-steward-check.py src/mr-steward-publish.py $out/
    find $out -name __pycache__ -prune -exec rm -r {} +
  '';
in
{
  home.activation.mrSteward = lib.hm.dag.entryAfter [ "writeBoundary" "aiAgents" ] ''
    dest="$HOME/.hermes/scripts"
    mkdir -p "$dest"
    if [ -d "$dest/mr_steward" ]; then chmod -R u+w "$dest/mr_steward"; rm -r "$dest/mr_steward"; fi
    cp -R ${package}/mr_steward "$dest/mr_steward"
    chmod -R u+w "$dest/mr_steward"
    install -m 0644 ${package}/mr-steward-check.py "$dest/mr-steward-check.py"
    install -m 0644 ${package}/mr-steward-publish.py "$dest/mr-steward-publish.py"
    install -m 0644 ${settingsFile} "$dest/mr_steward/settings.json"
  '';
}
