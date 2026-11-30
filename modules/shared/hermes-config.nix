{ config, lib, pkgs, ... }:

{
  # Hermes reads the policy from /etc/hermes (modules/darwin/home-manager.nix). This old
  # location stays as a copy because HERMES_MANAGED_DIR, once set, outlives a switch: a
  # tmux server or Herdr keeps it with __HM_SESS_VARS_SOURCED=1, so its new shells never
  # re-read the session variables, and Hermes ignores the policy when that folder is missing.
  home.file.".config/hermes/managed".source =
    import ./hermes-managed-policy.nix { inherit lib pkgs; };

  home.file.".hermes/plugins/delegation-tiering".source = ./config/hermes-plugins/delegation-tiering;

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
