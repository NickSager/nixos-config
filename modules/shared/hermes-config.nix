{ config, lib, pkgs, ... }:

let
  approvalDeny = [
    "*ansible-playbook*"
    "*doas*"
    "*fly*deploy*"
    "*gh*pr create*"
    "*gh*pr merge*"
    "*git*branch -D*"
    "*git*checkout --*"
    "*git*clean*"
    # Stage by path only: blanket staging sweeps up untracked .envrc and local notes.
    "*git*add -a*"
    "*git*add --all*"
    "*git*add -u*"
    "*git*add ."
    "*git*add . *"
    "*git*commit -a*"
    "*git*commit --all*"
    "git push"
    "git push origin"
    "git push -u origin"
    "git push --set-upstream origin"
    "*git*push*--all*"
    "*git*push*--mirror*"
    "*git*push*--force*"
    "*git*push*-f *"
    "*git*push* head"
    "*git*push* main*"
    "*git*push*+main*"
    "*git*push*:main*"
    "*git*push*refs/heads/main*"
    "*git*push*release/*"
    "*git*push*hotfix/*"
    "*git*reset --hard*"
    "*git*restore*"
    "*helm*install*"
    "*helm*uninstall*"
    "*helm*upgrade*"
    # kubectl: reads (get, describe, logs, top, events, explain, auth can-i, diff) stay
    # allowed; anything that changes the cluster, opens a shell in it, or reads a Secret
    # is blocked.
    "*kubectl*annotate*"
    "*kubectl*apply*"
    "*kubectl*attach*"
    "*kubectl*autoscale*"
    "*kubectl*certificate*"
    "*kubectl*cordon*"
    "*kubectl*cp *"
    "*kubectl*create*"
    "*kubectl*debug*"
    "*kubectl*delete*"
    "*kubectl*drain*"
    "*kubectl*edit*"
    "*kubectl*exec*"
    "*kubectl*expose*"
    "*kubectl*label*"
    "*kubectl*patch*"
    "*kubectl*replace*"
    "*kubectl*rollout*restart*"
    "*kubectl*rollout*undo*"
    "*kubectl*rollout*pause*"
    "*kubectl*rollout*resume*"
    "*kubectl*run *"
    "*kubectl*scale*"
    "*kubectl*secret*"
    "*kubectl*set *"
    "*kubectl*taint*"
    "*netlify*deploy*"
    "*pulumi*destroy*"
    "*pulumi*up*"
    "*railway*up*"
    "*rm -rf*"
    "*sudo*"
    "*terraform*apply*"
    "*terraform*destroy*"
    "*vercel*deploy*"
  ];

  # Atlassian Rovo MCP tool allowlist. Managed lists replace the user list wholesale,
  # so this is the complete set. Jira and Confluence writes are enabled; executeWrite
  # reaches write operations that are not exposed as primary tools. executeDestructive
  # is included because Atlassian puts Jira releases (create, update, release,
  # archive) behind it along with deletes; deletes need Nick's approval in chat.
  atlassianTools = [
    "getAccessibleAtlassianResources"
    "atlassianUserInfo"
    "discover"
    "executeRead"
    "executeWrite"
    "executeDestructive"
    "search"
    "getTeamworkGraphContext"
    "getTeamworkGraphObject"
    "getLoomVideo"
    # Jira
    "getJiraIssue"
    "searchJiraIssuesUsingJql"
    "createJiraIssue"
    "editJiraIssue"
    "addCommentToJiraIssue"
    "transitionJiraIssue"
    "getTransitionsForJiraIssue"
    # Confluence
    "getConfluenceContent"
    "searchConfluence"
    "createConfluencePage"
    "updateConfluencePage"
    "createConfluenceFooterComment"
    "createConfluenceInlineComment"
  ];

  managedDir = "${config.home.homeDirectory}/.config/hermes/managed";

  managedPolicy = pkgs.writeTextDir "config.yaml" (lib.generators.toYAML { } {
    mcp_servers.atlassian = {
      url = "https://mcp.atlassian.com/v2/mcp";
      connect_timeout = 120.0;
      auth = "oauth";
      enabled = true;
      tools.include = atlassianTools;
    };
    approvals = {
      mode = "smart";
      cron_mode = "deny";
      single_query_mode = "approve";
      unattended_mode = "deny";
      denial_breaker_threshold = 3;
      deny = approvalDeny;
    };
    delegation = {
      subagent_auto_approve = true;
      # Isolation tells every subagent to "commit your changes to your branch", which
      # committed vault notes and, after a stray `cd`, an untracked .envrc with secrets
      # to qxo-monorepo main. Commits are the parent's call, made by path.
      worktree_isolation = false;
    };
    dashboard = {
      show_token_analytics = true;
    };
    # Managed lists replace the user list wholesale, so Herdr's plugin stays listed here.
    plugins.enabled = [ "herdr-agent-state" "delegation-tiering" ];
    display = {
      interface = "tui";
      mouse_tracking = "buttons";
    };
    # Ctrl+B (the default) is Herdr's prefix and Ctrl+Space is tmux's.
    voice.record_key = "ctrl+q";
    voice.silence_duration = 1200;
    voice.max_recording_seconds = 1200;
    voice.barge_in = false;
    stt.provider = "local";
    compression.threshold_tokens = 200000;
    security = {
      tirith_enabled = true;
      tirith_path = "${pkgs.tirith}/bin/tirith";
    };
  });

in
{
  home.file.".config/hermes/managed".source = managedPolicy;
  home.sessionVariables.HERMES_MANAGED_DIR = managedDir;

  home.file.".hermes/plugins/delegation-tiering".source = ./config/hermes-plugins/delegation-tiering;

  home.activation.hermesManagedPolicy = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    /bin/launchctl setenv HERMES_MANAGED_DIR ${managedDir}
  '';

  # Every Hermes profile shares the default profile's skills and MCP logins
  # (mcp-tokens, e.g. Atlassian OAuth), so a skill or login added in any profile is
  # seen by all of them. `hermes profile create` writes a real skills copy; the next
  # activation folds anything only that copy has back into the shared root and
  # replaces the copy with the link. Run before a gateway uses a new profile: a
  # running gateway keeps a failed MCP login until it restarts.
  home.activation.hermesProfileShared = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    for name in skills mcp-tokens; do
      root="$HOME/.hermes/$name"
      [ -d "$root" ] || continue
      for profile in "$HOME"/.hermes/profiles/*/; do
        dir="''${profile%/}/$name"
        [ -L "$dir" ] && continue
        if [ -d "$dir" ]; then
          cp -Rn "$dir"/. "$root"/ 2>/dev/null || true
          rm -rf "$dir"
        fi
        ln -sfn "$root" "$dir"
      done
    done
  '';

  # Hermes installs as a git checkout that `hermes update` moves, which can drop
  # a local fix. Patches in config/hermes-patches are applied on every switch,
  # and the switch output warns when one conflicts or upstream no longer needs it.
  home.activation.hermesLocalPatches = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    PATH="${pkgs.git}/bin:$PATH" ${pkgs.python3}/bin/python3 ${./config/hermes-patches}/apply.py || true
  '';
}
