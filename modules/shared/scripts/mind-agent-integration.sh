#!/usr/bin/env bash

set -euo pipefail

die() {
  printf 'mind-agent-integration: %s\n' "$*" >&2
  exit 1
}

require_safe_relative_path() {
  case "$1" in
    ''|/*|.|./*|*/.|*/./*|..|../*|*/..|*/../*) die "refusing unsafe managed path: $1" ;;
  esac
}

validate_managed_path() {
  local root="$1"
  local rel="$2"
  local probe resolved_root resolved_probe

  [ -d "$root" ] || die "managed root is not a directory: $root"
  require_safe_relative_path "$rel"
  resolved_root="$(realpath "$root")"
  probe="$root/$rel"
  while [ ! -e "$probe" ] && [ ! -L "$probe" ]; do
    probe="${probe%/*}"
  done
  resolved_probe="$(realpath "$probe")"
  case "$resolved_probe" in
    "$resolved_root"|"$resolved_root"/*) ;;
    *) die "managed path escapes root: $rel" ;;
  esac
}

install_if_changed() {
  local source="$1"
  local target="$2"

  if [ -f "$target" ] && cmp -s "$source" "$target"; then
    return 0
  fi
  mkdir -p "$(dirname "$target")"
  chmod u+w "$target" 2>/dev/null || true
  install -m644 "$source" "$target"
}

sync_tree_if_changed() {
  local source="$1"
  local target="$2"
  local path rel link

  [ -d "$source" ] || die "tree source is not a directory: $source"
  mkdir -p "$target"
  while IFS= read -r -d '' path; do
    rel="${path#"$source"/}"
    if [ -d "$path" ]; then
      mkdir -p "$target/$rel"
    elif [ -L "$path" ]; then
      link="$(readlink "$path")"
      if [ ! -L "$target/$rel" ] || [ "$(readlink "$target/$rel")" != "$link" ]; then
        rm -f "$target/$rel"
        ln -s "$link" "$target/$rel"
      fi
    else
      install_if_changed "$path" "$target/$rel"
    fi
  done < <(find "$source" -mindepth 1 -print0)
}

apply_patch_if_needed() {
  local target="$1"
  local patchfile="$2"

  [ -f "$target" ] || die "patch target is not a file: $target"
  [ -f "$patchfile" ] || die "patch file is not a file: $patchfile"

  # Already applied (a rebuild where the upstream file was unchanged, so
  # sync-tree-if-changed left our patched copy in place): reverse-apply as a
  # dry run. Success there means the change is present, so this is a no-op.
  if patch -p1 --reverse --dry-run --force --silent "$target" < "$patchfile" >/dev/null 2>&1; then
    return 0
  fi

  chmod u+w "$target" 2>/dev/null || true
  # No .orig/.rej litter in the vault: a failure must be loud and clean,
  # because a half-patched hook is worse than an unpatched one.
  if ! patch -p1 --forward --silent --no-backup-if-mismatch -r /dev/null \
      "$target" < "$patchfile"; then
    die "local patch no longer applies to $target ($patchfile) — upstream likely changed it; re-cut or retire the patch"
  fi
}

replace_block() {
  local target="$1"
  local start="$2"
  local end="$3"
  local content="$4"
  local separator tmp

  mkdir -p "$(dirname "$target")"
  touch "$target"
  tmp="$(mktemp "${target}.tmp.XXXXXX")"
  awk -v start="$start" -v end="$end" '
    $0 == start { skipping = 1; next }
    skipping && $0 == end { skipping = 0; next }
    !skipping {
      lines[++count] = $0
      if ($0 !~ /^[[:space:]]*$/) last = count
    }
    END {
      for (i = 1; i <= last; i++) print lines[i]
    }
  ' "$target" > "$tmp"
  separator=''
  if [ -s "$tmp" ]; then
    separator=$'\n'
  fi
  {
    printf '%s' "$separator"
    printf '%s\n' "$start"
    cat "$content"
    printf '\n%s\n' "$end"
  } >> "$tmp"
  chmod --reference="$target" "$tmp" 2>/dev/null || chmod 644 "$tmp"
  if cmp -s "$tmp" "$target"; then
    rm -f "$tmp"
  else
    mv "$tmp" "$target"
  fi
}

export_skills() {
  local mind_dir="$1"
  local commands="$mind_dir/.claude/commands"
  local manifest="$mind_dir/.obsidian-mind-om-skill-files"
  local stage_manifest="$mind_dir/.obsidian-mind-stage-paths"
  local next_manifest
  local command name skill_dir description skill_file rel
  # `obsidian daily:read` and `obsidian tasks daily ...` both create an empty
  # daily note at the vault root when none exists, so exported skills read
  # existing files instead and skip the daily-note task listing.
  # shellcheck disable=SC2016 # backticks are literal Markdown
  local daily_read_fix='s/: `obsidian daily:read`$/ (`YYYY-MM-DD.md` at the vault root). Read only files that already exist; never run `obsidian daily:read`, which creates an empty note when none exists./'
  # shellcheck disable=SC2016 # backticks are literal Markdown
  local daily_tasks_fix='s/^\([0-9]*\)\. List Obsidian-tracked tasks: `obsidian tasks daily todo`.*$/\1. Skip daily-note tasks: never run `obsidian tasks daily todo`, which creates an empty daily note when none exists. The injected Open Tasks section already covers checkbox tasks in active notes and the vault root./'

  [ -d "$commands" ] || die "missing upstream command directory: $commands"
  next_manifest="$(mktemp "${manifest}.tmp.XXXXXX")"
  if [ -f "$manifest" ]; then
    cat "$manifest" >> "$stage_manifest"
  fi
  for command in "$commands"/om-*.md; do
    [ -f "$command" ] || continue
    name="$(basename "$command" .md)"
    skill_dir="$mind_dir/.agents/skills/$name"
    description="$(awk '
      NR == 1 && $0 == "---" { frontmatter = 1; next }
      frontmatter && /^description:[[:space:]]*/ { print; exit }
      frontmatter && $0 == "---" { exit }
    ' "$command")"
    [ -n "$description" ] || description="description: Run the upstream $name workflow from obsidian-mind."
    mkdir -p "$skill_dir"
    skill_file="$(mktemp)"
    {
      printf '%s\n' '---' "name: $name" "$description" '---' ''
      if grep -q 'SessionStart' "$command"; then
        printf '%s\n' \
          '## Cross-agent context' \
          '' \
          'References to SessionStart context are conditional. If the current session does not already contain that context, run the following command from the Notes vault root and use its output as the missing injection:' \
          '' \
          '```bash' \
          "CLAUDE_PROJECT_DIR=\"\$PWD\" node --experimental-strip-types .claude/scripts/session-start.ts </dev/null" \
          '```' \
          ''
      fi
      awk '
        NR == 1 && $0 == "---" { frontmatter = 1; next }
        frontmatter && $0 == "---" { frontmatter = 0; next }
        !frontmatter { print }
      ' "$command" | sed -e "$daily_read_fix" -e "$daily_tasks_fix"
    } > "$skill_file"
    install_if_changed "$skill_file" "$skill_dir/SKILL.md"
    rm -f "$skill_file"
    printf '.agents/skills/%s/SKILL.md\n' "$name" >> "$next_manifest"
  done

  [ -s "$next_manifest" ] || die "no om-* commands were exported"
  sort -u "$next_manifest" -o "$next_manifest"
  if [ -f "$manifest" ]; then
    while IFS= read -r rel; do
      [ -n "$rel" ] || continue
      grep -Fqx "$rel" "$next_manifest" && continue
      validate_managed_path "$mind_dir" "$rel"
      case "$rel" in
        .agents/skills/om-*/SKILL.md) rm -f "$mind_dir/$rel" ;;
        *) die "refusing unexpected stale OM skill path: $rel" ;;
      esac
    done < "$manifest"
  fi
  install_if_changed "$next_manifest" "$manifest"
  cat "$next_manifest" >> "$stage_manifest"
  printf '.obsidian-mind-om-skill-files\n' >> "$stage_manifest"
  rm -f "$next_manifest"
}

configure_instructions() {
  local mind_dir="$1"
  local global_content="$2"
  local hermes_content="$3"
  local profile_dir

  replace_block \
    "$mind_dir/brain/CLAUDE-global.md" \
    '<!-- NIX-MANAGED: OM PROJECT RECORDING START -->' \
    '<!-- NIX-MANAGED: OM PROJECT RECORDING END -->' \
    "$global_content"
  replace_block \
    "$HOME/.hermes/SOUL.md" \
    '<!-- NIX-MANAGED: OM PROJECT RECORDING START -->' \
    '<!-- NIX-MANAGED: OM PROJECT RECORDING END -->' \
    "$hermes_content"
  for profile_dir in "$HOME/.hermes/profiles"/*; do
    [ -d "$profile_dir" ] || continue
    replace_block \
      "$profile_dir/SOUL.md" \
      '<!-- NIX-MANAGED: OM PROJECT RECORDING START -->' \
      '<!-- NIX-MANAGED: OM PROJECT RECORDING END -->' \
      "$hermes_content"
  done
}

configure_codex() {
  local wrapper="$1"
  local config="$HOME/.codex/config.toml"
  local separator stripped

  mkdir -p "$(dirname "$config")"
  touch "$config"
  stripped="$(mktemp "${config}.tmp.XXXXXX")"
  awk '
    $0 == "# NIX-MANAGED OM MCP START" { managed = 1; next }
    managed && $0 == "# NIX-MANAGED OM MCP END" { managed = 0; next }
    managed { next }
    $0 == "[mcp_servers.om]" { legacy = 1; next }
    legacy && /^\[/ { legacy = 0 }
    !legacy {
      lines[++count] = $0
      if ($0 !~ /^[[:space:]]*$/) last = count
    }
    END {
      for (i = 1; i <= last; i++) print lines[i]
    }
  ' "$config" > "$stripped"
  separator=''
  if [ -s "$stripped" ]; then
    separator=$'\n'
  fi
  {
    printf '%s' "$separator"
    printf '%s\n%s\n%s\n%s\n%s\n' \
      '# NIX-MANAGED OM MCP START' \
      '[mcp_servers.om]' \
      "command = \"$wrapper\"" \
      'args = []' \
      '# NIX-MANAGED OM MCP END'
  } >> "$stripped"
  chmod --reference="$config" "$stripped" 2>/dev/null || chmod 600 "$stripped"
  mv "$stripped" "$config"
}

configure_claude() {
  local wrapper="$1"
  local config="$HOME/.claude.json"
  local tmp

  mkdir -p "$(dirname "$config")"
  if [ ! -s "$config" ]; then
    printf '{}\n' > "$config"
  elif ! "$JQ_BIN" empty "$config" >/dev/null 2>&1; then
    die "refusing to replace invalid JSON in $config"
  fi
  tmp="$(mktemp "${config}.tmp.XXXXXX")"
  "$JQ_BIN" --arg wrapper "$wrapper" \
    ".mcpServers.om = {type: \"stdio\", command: \$wrapper, args: [], env: {}}" \
    "$config" > "$tmp"
  chmod --reference="$config" "$tmp" 2>/dev/null || chmod 600 "$tmp"
  mv "$tmp" "$config"
}

configure_hermes_home() {
  local hermes_home="$1"
  local wrapper="$2"
  local shared_skills_dir="$3"
  local hermes_skills_dir="$4"
  local config="$hermes_home/config.yaml"
  local tmp

  mkdir -p "$(dirname "$config")"
  [ -s "$config" ] || printf '{}\n' > "$config"
  tmp="$(mktemp "${config}.tmp.XXXXXX")"
  OM_WRAPPER="$wrapper" SHARED_SKILLS="$shared_skills_dir" HERMES_SKILLS="$hermes_skills_dir" "$YQ_BIN" eval '
    .skills.external_dirs = ((.skills.external_dirs // []) + [strenv(SHARED_SKILLS), strenv(HERMES_SKILLS)] | unique) |
    .mcp_servers.om = {
      "command": strenv(OM_WRAPPER),
      "args": []
    }
  ' "$config" > "$tmp"
  chmod --reference="$config" "$tmp" 2>/dev/null || chmod 600 "$tmp"
  mv "$tmp" "$config"
}

configure_hermes() {
  local wrapper="$1"
  local shared_skills_dir="$2"
  local hermes_skills_dir="$3"
  local profile_dir

  configure_hermes_home "$HOME/.hermes" "$wrapper" "$shared_skills_dir" "$hermes_skills_dir"
  for profile_dir in "$HOME/.hermes/profiles"/*; do
    [ -d "$profile_dir" ] || continue
    configure_hermes_home "$profile_dir" "$wrapper" "$shared_skills_dir" "$hermes_skills_dir"
  done
}

configure_clients() {
  local mind_dir="$1"
  local wrapper="$2"

  : "${JQ_BIN:?JQ_BIN must point to jq}"
  : "${YQ_BIN:?YQ_BIN must point to yq}"
  configure_codex "$wrapper"
  configure_claude "$wrapper"
  configure_hermes "$wrapper" "$mind_dir/.agents/skills" "$mind_dir/.hermes/skills"
}

git_sync() {
  local mind_dir="$1"
  local revision="$2"
  local stage_manifest="$mind_dir/.obsidian-mind-stage-paths"
  local marker="$mind_dir/.obsidian-mind-revision"
  local short_revision="${revision:0:12}"
  local initial=0
  local rel marker_source
  local -a paths=()

  marker_source="$(mktemp)"
  printf '%s\n' "$revision" > "$marker_source"
  install_if_changed "$marker_source" "$marker"
  rm -f "$marker_source"
  printf '.obsidian-mind-revision\n' >> "$stage_manifest"

  if [ ! -d "$mind_dir/.git" ]; then
    git -C "$mind_dir" init -b main >/dev/null
    initial=1
  fi
  git -C "$mind_dir" config user.name >/dev/null 2>&1 || \
    git -C "$mind_dir" config user.name 'Nix obsidian-mind updater'
  git -C "$mind_dir" config user.email >/dev/null 2>&1 || \
    git -C "$mind_dir" config user.email 'obsidian-mind@nix.local'

  sort -u "$stage_manifest" -o "$stage_manifest"
  while IFS= read -r rel; do
    [ -n "$rel" ] || continue
    validate_managed_path "$mind_dir" "$rel"
    paths+=("$rel")
    git -C "$mind_dir" add -A -- "$rel"
  done < "$stage_manifest"

  if ! git -C "$mind_dir" diff --cached --quiet -- "${paths[@]}"; then
    if [ "$initial" -eq 1 ]; then
      git -C "$mind_dir" commit -m "Initialize obsidian-mind at $short_revision" -- "${paths[@]}" >/dev/null
    else
      git -C "$mind_dir" commit -m "Update obsidian-mind to $short_revision" -- "${paths[@]}" >/dev/null
    fi
  fi
  rm -f "$stage_manifest"
}

case "${1:-}" in
  validate-managed-path)
    [ "$#" -eq 3 ] || die 'usage: validate-managed-path ROOT REL'
    validate_managed_path "$2" "$3"
    ;;
  install-if-changed)
    [ "$#" -eq 3 ] || die 'usage: install-if-changed SOURCE TARGET'
    install_if_changed "$2" "$3"
    ;;
  sync-tree-if-changed)
    [ "$#" -eq 3 ] || die 'usage: sync-tree-if-changed SOURCE TARGET'
    sync_tree_if_changed "$2" "$3"
    ;;
  apply-patch-if-needed)
    [ "$#" -eq 3 ] || die 'usage: apply-patch-if-needed TARGET PATCHFILE'
    apply_patch_if_needed "$2" "$3"
    ;;
  export-skills)
    [ "$#" -eq 2 ] || die 'usage: export-skills MIND_DIR'
    export_skills "$2"
    ;;
  configure-instructions)
    [ "$#" -eq 4 ] || die 'usage: configure-instructions MIND_DIR GLOBAL_CONTENT HERMES_CONTENT'
    configure_instructions "$2" "$3" "$4"
    ;;
  configure-clients)
    [ "$#" -eq 3 ] || die 'usage: configure-clients MIND_DIR WRAPPER'
    configure_clients "$2" "$3"
    ;;
  git-sync)
    [ "$#" -eq 3 ] || die 'usage: git-sync MIND_DIR REVISION'
    git_sync "$2" "$3"
    ;;
  *)
    die 'expected validate-managed-path, install-if-changed, sync-tree-if-changed, apply-patch-if-needed, export-skills, configure-instructions, configure-clients, or git-sync'
    ;;
esac
