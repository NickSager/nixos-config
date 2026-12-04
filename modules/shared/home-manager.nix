{ config, pkgs, lib, user ? "nsager", ... }:

let name = "Nick Sager";
    email = "sager.nick@gmail.com";
    workGitRemote = "hasconfig:remote.*.url:git@gitlab.com:beacon-ecm/**"; in
{

  neovim = {
    enable = true;
    # Explicit: no plugin here uses Neovim's python3/ruby remote-plugin
    # providers (LSP/DAP/REPL tools all shell out as external processes).
    withPython3 = false;
    withRuby = false;
    extraConfig = ''
    '';
  };

  direnv = {
      enable = true;
      enableZshIntegration = true;
      nix-direnv.enable = true;
    };

  zsh = {
    enable = true;
    autocd = false;
    autosuggestion = {
        enable = true;
    };
    cdpath = [ "~/.local/share/src" ];
    oh-my-zsh = {
      enable = true;
      plugins = [ "git" "starship" "poetry" ];
      theme = "robbyrussell";
    };
    sessionVariables = {
      # Environment Variables
      EDITOR = "nvim";
      VISUAL = "nvim";
      # ANTHROPIC_API_KEY="$(cat ~/.ssh/anthropic_api_key)";
    };
    shellAliases = {
      cat="bat";
      cd="z";
      cl="clear";
      nm="nmap -sC -sV -oN nmap";
      v="nvim";
      c="claude";
      ca="claude agents";

      # Eza
      # ls="eza --color=always --long --git --no-filesize --icons=always --no-time --no-user --no-permissions";
      ls="eza --git --icons=always";
      l="eza -l --icons --git -a";
      lt="eza --tree --level=2 --long --icons --git";
      ltree="eza --tree --level=2  --icons --git";
    };
    syntaxHighlighting = {
      enable = true;
    };

    initContent = '' #initExtraFirst for beginning in zshrc
      # Other way to start w/ nix initialization
      # initContent = lib.mkBefore
      #   if [[ -f /nix/var/nix/profiles/default/etc/profile.d/nix-daemon.sh ]]; then
      #     . /nix/var/nix/profiles/default/etc/profile.d/nix-daemon.sh
      #     . /nix/var/nix/profiles/default/etc/profile.d/nix.sh
      #   fi

      # ---- ALIASES -----
      e() {
          emacsclient -t "$@"
      }

      # lazygit, then cd to the repo or worktree it was in when it quit. lazygit writes that
      # directory to LAZYGIT_NEW_DIR_FILE; a file per call keeps parallel panes apart.
      lg() {
          local newdir_file
          newdir_file=$(mktemp -t lazygit-newdir) || return
          LAZYGIT_NEW_DIR_FILE="$newdir_file" lazygit "$@"
          local exit_code=$?
          if [[ -s "$newdir_file" ]]; then
              builtin cd "$(<"$newdir_file")"
          fi
          rm -f "$newdir_file"
          return $exit_code
      }

      # Claude GUI
      # alias claude-desktop='nohup claude-desktop > /dev/null 2>&1 & disown'

      # Set Work Directory
      export Work="$HOME/Documents/Workspace/"

      # Remove history data we don't want to see
      export HISTIGNORE="pwd:ls:cd"

      # ---- FZF -----

      # Set up fzf key bindings and fuzzy completion
      eval "$(fzf --zsh)"

      # -- Use fd instead of fzf --
      export FZF_DEFAULT_COMMAND="fd --hidden --strip-cwd-prefix --exclude .git"
      export FZF_CTRL_T_COMMAND="$FZF_DEFAULT_COMMAND"
      export FZF_ALT_C_COMMAND="fd --type=d --hidden --strip-cwd-prefix --exclude .git"

      # Use fd (https://github.com/sharkdp/fd) for listing path candidates.
      # - The first argument to the function ($1) is the base path to start traversal
      # - See the source code (completion.{bash,zsh}) for the details.
      _fzf_compgen_path() {
        fd --hidden --exclude .git . "$1"
      }

      # Use fd to generate the list for directory completion
      _fzf_compgen_dir() {
        fd --type=d --hidden --exclude .git . "$1"
      }

      show_file_or_dir_preview="if [ -d {} ]; then eza --tree --color=always {} | head -200; else bat -n --color=always --line-range :500 {}; fi"

      export FZF_CTRL_T_OPTS="--preview '$show_file_or_dir_preview'"
      export FZF_ALT_C_OPTS="--preview 'eza --tree --color=always {} | head -200'"

      # Advanced customization of fzf options via _fzf_comprun function
      # - The first argument to the function is the name of the command.
      # - You should make sure to pass the rest of the arguments to fzf.
      _fzf_comprun() {
        local command=$1
        shift

        case "$command" in
          cd)           fzf --preview 'eza --tree --color=always {} | head -200' "$@" ;;
          export|unset) fzf --preview 'echo {}' "$@" ;;
          ssh)          fzf --preview 'dig {}'                   "$@" ;;
          *)            fzf --preview "$show_file_or_dir_preview" "$@" ;;
        esac
      }


      # Set XDG_CONFIG_HOME
      export XDG_CONFIG_HOME="$HOME/.config"

      # ---- MISC -----
      export STARSHIP_CONFIG=~/.config/starship.toml
      eval "$(starship init zsh)"

      eval "$(zoxide init zsh)"
      eval "$(atuin init zsh --disable-up-arrow)"
      # eval "$(direnv hook zsh)"

      # Pipx Path
      # export PATH="$PATH:/Users/nick/.local/bin"
      # eval "$(/opt/homebrew/bin/brew shellenv)"

      # Ruby Path
      export PATH="/opt/homebrew/opt/ruby/bin:$PATH"

      # Nix Path
      export PATH="$HOME/.nix-profile/bin:$PATH"

      # Remove history data we don't want to see
      export HISTIGNORE="pwd:ls:cd"
    '';
  };

  git = {
    enable = true;
    # .superpowers/ is the superpowers plugin's repo-local SDD working state;
    # its path is script-computed with no override, so it is ignored globally.
    ignores = [ "*.swp" ".superpowers/" ];
    includes = [
      {
        condition = workGitRemote;
        contentSuffix = "work-git-identity-required.gitconfig";
        contents.user = {
          name = "";
          email = "";
        };
      }
      {
        condition = workGitRemote;
        path = "~/.config/git/work-identity.gitconfig";
      }
    ];
    lfs = {
      enable = true;
    };
    settings = {
      user = {
        name = name;
        email = email;
      };
      init.defaultBranch = "main";
      core = {
	    editor = "nvim";
        autocrlf = "input";
      };
      # commit.gpgsign = true; # Uncomment to use secrets, else system figures out
      pull.rebase = true;
      rebase.autoStash = true;
    };
  };

  vim = {
    enable = true;
    plugins = with pkgs.vimPlugins; [ vim-airline vim-airline-themes vim-tmux-navigator ];
    settings = { ignorecase = true; };
    extraConfig = ''
      "" General
      set number
      set history=1000
      set nocompatible
      set modelines=0
      set encoding=utf-8
      set scrolloff=3
      set showmode
      set showcmd
      set hidden
      set wildmenu
      set wildmode=list:longest
      set cursorline
      set ttyfast
      set nowrap
      set ruler
      set backspace=indent,eol,start
      set laststatus=2
      set clipboard=unnamedplus

      " Dir stuff
      set nobackup
      set nowritebackup
      set noswapfile
      set backupdir=~/.config/vim/backups
      set directory=~/.config/vim/swap

      " Relative line numbers for easy movement
      set relativenumber
      set rnu

      "" Whitespace rules
      set tabstop=8
      set shiftwidth=2
      set softtabstop=2
      set expandtab

      "" Searching
      set incsearch
      set gdefault

      "" Statusbar
      set nocompatible " Disable vi-compatibility
      set laststatus=2 " Always show the statusline
      let g:airline_theme='bubblegum'
      let g:airline_powerline_fonts = 1

      "" Local keys and such
      let mapleader=","
      let maplocalleader=" "

      "" Change cursor on mode
      :autocmd InsertEnter * set cul
      :autocmd InsertLeave * set nocul

      "" File-type highlighting and configuration
      syntax on
      filetype on
      filetype plugin on
      filetype indent on

      "" Paste from clipboard
      nnoremap <Leader>, "+gP

      "" Copy from clipboard
      xnoremap <Leader>. "+y

      "" Move cursor by display lines when wrapping
      nnoremap j gj
      nnoremap k gk

      "" Map leader-q to quit out of window
      nnoremap <leader>q :q<cr>

      "" Move around split
      nnoremap <C-h> <C-w>h
      nnoremap <C-j> <C-w>j
      nnoremap <C-k> <C-w>k
      nnoremap <C-l> <C-w>l

      "" Easier to yank entire line
      nnoremap Y y$

      "" Move buffers
      nnoremap <tab> :bnext<cr>
      nnoremap <S-tab> :bprev<cr>

      "" Like a boss, sudo AFTER opening the file to write
      cmap w!! w !sudo tee % >/dev/null

      let g:startify_lists = [
        \ { 'type': 'dir',       'header': ['   Current Directory '. getcwd()] },
        \ { 'type': 'sessions',  'header': ['   Sessions']       },
        \ { 'type': 'bookmarks', 'header': ['   Bookmarks']      }
        \ ]

      let g:startify_bookmarks = [
        \ '~/.local/share/src',
        \ ]

      let g:airline_theme='bubblegum'
      let g:airline_powerline_fonts = 1
      '';
     };

  alacritty = {
    enable = true;
    settings = {
      cursor = {
        style = "Block";
      };

      window = {
        opacity = 1.0;
        padding = {
          x = 6;
          y = 6;
        };
        decorations = "buttonless"; # full, buttonless, None
      };

      env = {
        TERM = "xterm-256color";
      };

      font = {
        normal = {
          family = "MesloLGS NF";
          style = "Regular";
        };
        size = lib.mkMerge [
          (lib.mkIf pkgs.stdenv.hostPlatform.isLinux 10)
          (lib.mkIf pkgs.stdenv.hostPlatform.isDarwin 11)
        ];
      };

      keyboard.bindings = lib.optionals pkgs.stdenv.hostPlatform.isDarwin [
        {
          key = "H";
          mods = "Control|Alt";
          chars = builtins.fromJSON ''"\u001b[104;7u"'';
        }
        {
          key = "J";
          mods = "Control|Alt";
          chars = builtins.fromJSON ''"\u001b[106;7u"'';
        }
        {
          key = "K";
          mods = "Control|Alt";
          chars = builtins.fromJSON ''"\u001b[107;7u"'';
        }
        {
          key = "L";
          mods = "Control|Alt";
          chars = builtins.fromJSON ''"\u001b[108;7u"'';
        }
        {
          key = "[";
          mods = "Control|Alt";
          chars = builtins.fromJSON ''"\u001b[91;7u"'';
        }
        {
          key = "]";
          mods = "Control|Alt";
          chars = builtins.fromJSON ''"\u001b[93;7u"'';
        }
        {
          key = "H";
          mods = "Alt";
          chars = builtins.fromJSON ''"\u001b[104;3u"'';
        }
        {
          key = "J";
          mods = "Alt";
          chars = builtins.fromJSON ''"\u001b[106;3u"'';
        }
        {
          key = "K";
          mods = "Alt";
          chars = builtins.fromJSON ''"\u001b[107;3u"'';
        }
        {
          key = "L";
          mods = "Alt";
          chars = builtins.fromJSON ''"\u001b[108;3u"'';
        }
      ];

      colors = {
        primary = {
          background = "0x1f2528";
          foreground = "0xc0c5ce";
        };

        normal = {
          black = "0x1f2528";
          red = "0xec5f67";
          green = "0x99c794";
          yellow = "0xfac863";
          blue = "0x6699cc";
          magenta = "0xc594c5";
          cyan = "0x5fb3b3";
          white = "0xc0c5ce";
        };

        bright = {
          black = "0x65737e";
          red = "0xec5f67";
          green = "0x99c794";
          yellow = "0xfac863";
          blue = "0x6699cc";
          magenta = "0xc594c5";
          cyan = "0x5fb3b3";
          white = "0xd8dee9";
        };
      };
    };
  };

  ssh = {
    enable = true;
    includes = [
      (lib.mkIf pkgs.stdenv.hostPlatform.isLinux
        "/home/${user}/.ssh/config_external"
      )
      (lib.mkIf pkgs.stdenv.hostPlatform.isDarwin
        "/Users/${user}/.ssh/config_external"
      )
    ];
    enableDefaultConfig = false;
    settings."*" = {
      AddKeysToAgent = "yes";
      ControlMaster = "auto";
      ControlPath = "~/.ssh/master-%r@%n:%p";
      ControlPersist = "10m";
      ServerAliveInterval = 60;
    };
  };

  tmux = {
    enable = true;
    shell = "${pkgs.zsh}/bin/zsh";
    sensibleOnTop = false;
    plugins = with pkgs.tmuxPlugins; [
      vim-tmux-navigator
      # sensible
      yank
      prefix-highlight
      resurrect
      continuum
      # {
      #   plugin = catppuccin;
      #   extraConfig = ''
      #     # Catpuccin setup
      #     set -g @catppuccin_flavour 'mocha'  # Themes: latte, frappe, macchiato, mocha
      #     set -g @catppuccin_window_left_separator ""
      #     set -g @catppuccin_window_right_separator " "
      #     set -g @catppuccin_window_middle_separator " █"
      #     set -g @catppuccin_window_number_position "right"
      #     set -g @catppuccin_window_default_fill "number"
      #     set -g @catppuccin_window_default_text "#W"
      #     set -g @catppuccin_window_current_fill "number"
      #     set -g @catppuccin_window_current_text "#W#{?window_zoomed_flag,(),}"
      #     set -g @catppuccin_status_modules_right "directory meetings date_time"
      #     set -g @catppuccin_status_modules_left "session"
      #     set -g @catppuccin_status_left_separator  " "
      #     set -g @catppuccin_status_right_separator " "
      #     set -g @catppuccin_status_right_separator_inverse "no"
      #     set -g @catppuccin_status_fill "icon"
      #     set -g @catppuccin_status_connect_separator "no"
      #     set -g @catppuccin_directory_text "#{b:pane_current_path}"
      #     set -g @catppuccin_date_time_text "%H:%M"
      #   '';
      # }
      {
        plugin = tokyo-night-tmux;
        extraConfig = ''
          # TokyoNight Setup. Recommend bc (netspeed, git), jq (git), nowplaying-cli (mac)
          set -g @tokyo-night-tmux_theme night    # storm | day | default to 'night'
          set -g @tokyo-night-tmux_transparent 1  # 1 or 0
          set -g @tokyo-night-tmux_show_hostname 1
          set -g @tokyo-night-tmux_show_datetime 1
          set -g @tokyo-night-tmux_show_battery_widget 1
          set -g @tokyo-night-tmux_window_tidy_icons 0  # No extra spaces between icons
          set -g @tokyo-night-tmux_window_id_style hsquare
          set -g @tokyo-night-tmux_pane_id_style super
          set -g @tokyo-night-tmux_zoom_id_style dsquare
        '';
      }
      tmux-fzf # prefix-F
      # {
      #   plugin = dracula;
      #   extraConfig = ''
      #     set -g @dracula-show-battery false
      #     set -g @dracula-show-powerline true
      #     set -g @dracula-refresh-rate 10
      #   '';
      # }
    ];
    terminal = "tmux-256color";
    prefix = "C-Space";
    escapeTime = 0;
    historyLimit = 100000;
    extraConfig = ''
      # Color Options
      # set-option -g default-terminal 'screen-256color'
      set -as terminal-features ',xterm-256color:RGB'
      set -s extended-keys on
      set -s extended-keys-format csi-u

      unbind C-b
      # set -g prefix C-Space
      set -g focus-events on           # Remove Vim mode delays
      set -g mouse on
      set -g base-index 1              # start indexing windows at 1 instead of 0
      set -g pane-base-index 1
      set -g detach-on-destroy off     # don't exit from tmux when closing a session
      set -g history-limit 1000000     # increase history size (from 2,000)
      set -g renumber-windows on       # renumber all windows when any window is closed
      set -g set-clipboard on          # use system clipboard
      set -g status-position top       # macOS / darwin style
      setw -g mode-keys vi
      set -g pane-active-border-style 'fg=magenta,bg=default'
      set -g pane-border-style 'fg=brightblack,bg=default'
      bind C-Space send-prefix
      bind R source-file ~/.config/tmux/tmux.conf # Reset tmux

      # Resurrect (prefix-^-s and prefix-^-r)
      # set -g @resurrect-dir '/Users/nsager/.cache/tmux/resurrect'
      set -g @resurrect-capture-pane-contents 'on'
      set -g @resurrect-pane-contents-area 'visible'
      set -g @continuum-save-interval '5' # minutes
      set -g @continuum-restore 'off' # restore tmux on tmux start
      set -g @resurrect-strategy-nvim 'session'

      # Use Alt-arrow keys without prefix key to switch panes
      bind -n M-Left select-pane -L
      bind -n M-Right select-pane -R
      bind -n M-Up select-pane -U
      bind -n M-Down select-pane -D

      # Shift arrow to switch windows
      bind -n S-Left  previous-window
      bind -n S-Right next-window

      # Shift Alt vim keys to switch windows
      bind -n M-H previous-window
      bind -n M-L next-window

      # VI keybindings
      bind-key -T copy-mode-vi v send-keys -X begin-selection
      bind-key -T copy-mode-vi C-v send-keys -X rectangle-toggle
      bind-key -T copy-mode-vi y send-keys -X copy-selection-and-cancel

      bind '_' split-window -v -c "#{pane_current_path}"
      bind '|' split-window -h -c "#{pane_current_path}"

      # Darwin-specific fix for tmux 3.5a with sensible plugin
      # This MUST be at the very end of the config
      # set -g default-command "$SHELL"
      '';
    };
}
