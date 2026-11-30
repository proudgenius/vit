# Collaborating with Vit

Vit shares the **edit** — timeline cuts, color grades, audio levels. It does **not** upload video files. Share footage the way you already do (shared drive, Dropbox, server).

**Prerequisites:** Vit installed, Git installed, `vit install-resolve` run once, Resolve restarted. See the main [README](../README.md) if any command is not found.

---

## Before anyone starts

1. On your Git server (**GitHub**, **Gitea**, GitLab, or one on your own network), create a **new empty repository** — no README, no license file.
2. Copy the **HTTPS clone URL** (e.g. `https://github.com/yourname/your-repo.git`).

---

## Person who starts the project (once, in Terminal)

1. Navigate to where you want the project folder:
   ```bash
   cd ~/Documents
   ```
2. Create and enter the Vit project:
   ```bash
   vit init my-project
   cd my-project
   ```
3. Open **DaVinci Resolve**, open your project and timeline.
4. Open the **Vit Panel** (`Workspace → Scripts → Vit Panel`). If it asks for a folder, choose the `my-project` folder (the one containing `.vit`).
   - If the panel doesn't appear, quit Resolve, run `export VIT_PROJECT_DIR="$HOME/Documents/my-project"` in Terminal, then reopen Resolve.
5. In the panel, click **Save Version** to create the first snapshot.
6. Back in Terminal, connect to your shared repo:
   ```bash
   vit collab setup
   ```
   Paste the empty repo URL when prompted. Sign in to your Git server if asked.
7. Send the `vit clone …` line Terminal prints to your collaborators.

---

## Collaborators joining (once, in Terminal)

1. Navigate to where you want the project folder:
   ```bash
   cd ~/Documents
   ```
2. Clone using the command your lead sent:
   ```bash
   vit clone https://github.com/yourname/your-repo.git
   cd your-repo
   ```
3. Pull the latest timeline state:
   ```bash
   vit checkout main
   ```
4. Copy your team's footage onto your machine (any local path is fine — you can relink in Resolve).
5. Open **DaVinci Resolve**, open your project.
6. Open the **Vit Panel** (`Workspace → Scripts → Vit Panel`), click **Switch Branch**, and choose `main` to restore the timeline.
7. **Relink** any offline clips in Resolve if you see red media.
8. Create your own branch (agree on a naming convention with your team):
   ```bash
   vit branch your-name
   ```

From here, everything happens in the Vit Panel inside Resolve.

---

## Every work session (Vit Panel)

1. Open the **Vit Panel** in Resolve.
2. Click **Pull** to fetch the latest changes from the team.
3. Click **Switch Branch** → select your branch to restore the timeline.
4. Edit in Resolve as usual.
5. Click **Save Version** to record your changes.
6. Click **Push** to share your work.

---

## Merging work (lead / editor, Vit Panel)

1. Click **Pull** to get everyone's latest commits.
2. Click **Switch Branch** → select `main` (or whichever branch your team merges into).
3. Click **Merge** → select the branch to bring in. The panel shows a summary of changes and flags any conflicts.
4. Click **Push** to share the merged result.
5. Tell teammates to **Pull** and **Switch Branch** in their panels to see the merged timeline.

For complex cross-domain conflicts (e.g., a clip deleted on one branch while color-graded on another), use the CLI for full AI-assisted resolution:
```bash
vit merge other-persons-branch
```

---

## Troubleshooting

| Problem | Fix |
|---------|-----|
| "Not a vit project" | Make sure you're in the folder that contains `.vit`. |
| "No vit project" in Resolve | Open the panel and pick the correct folder, or set `VIT_PROJECT_DIR` to that folder and restart Resolve. |
| Timeline looks wrong after clone | Run `vit checkout main` in Terminal, then **Switch Branch** in the panel. |
| `vit collab setup` fails | Make sure the remote repo is **empty** (no files), then try again. `vit remote check` says whether the server answers and accepts your sign-in. |
| Red media after switching branches | Footage paths differ — use Resolve's **Relink** to point clips at your local footage. |

For anything else, see the main [README](../README.md).

## A local server and an online one

A project can have more than one remote, for example a Gitea on your own
network and a copy online. `vit collab setup` offers to add the second after
the first, or add them yourself:

```bash
vit remote add local  http://localhost:3000/you/film.git
vit remote add online https://gitea.example.com/you/film.git
vit remote check        # does each one answer and accept the sign-in?
vit push                # sends to every remote
```

- `vit push` goes to every remote and reports each one. If one is off or out
  of reach, the others still get the push, and the command exits with code 1.
  `vit push --remote online` sends to one.
- `vit pull` pulls from the remote the branch tracks, or `origin`. With
  several remotes and neither of those, name one: `vit pull --remote local`.
- The panel's Push and Pull buttons, and the Push and Pull entries in
  Resolve's Scripts menu, do the same: Push goes to every remote and lists
  each one's result, Pull comes from the remote the branch tracks, or
  `origin`.

Signing in over HTTPS: use your username and an **access token** as the
password (Gitea: Settings > Applications > Generate New Token, with repository
read and write). Set a credential helper so git remembers it, then push once
from a terminal to enter it:

```bash
git config --global credential.helper osxkeychain   # macOS
git config --global credential.helper manager       # Windows
git config --global credential.helper store         # Linux (saved unencrypted)
```

When vit runs without a terminal (from an assistant, a hook, or the panel
inside Resolve) it never waits for a sign-in prompt: the push or pull fails
straight away and says to sign in once from a terminal.

A server with a self-signed certificate is refused until git is told to trust
that certificate:

```bash
git config --global http.https://nas.local/.sslCAInfo /path/to/server-cert.pem
```

A token written into a URL (`https://you:token@host/...`) works, but it is
stored in plain text in the project's `.git/config`. Vit never prints the
sign-in part of an address (it shows `https://***@host/...`, user name
included, since a token is often put in the user name's place); a credential
helper is the better place for it.
