# Project copy: design

**Status: waiting for the user's approval.**

Piece 3 of `docs/superpowers/plans/roadmap.md`, branch `feat/project-copy`. It builds "The copy" and "Approving" from `2026-12-17-agent-library-design.md`.

## Why

Prove that the user's real files are safe before an AI edits anything. It fails if a real file is lost, overwritten or changed without approval.

## What the user can do

On the `/docs` page:

1. **Make a copy** of a project by its folder name. Gives back the copy's ID.
2. **Show changes** made in a copy.
3. **Approve** them. They appear in the real project, uncommitted.

To test, the user edits a file in the copy through Docker Desktop, playing the Coder's part. Later, starting a task makes the copy automatically.

## Decided by the user

- A clash means the same lines, or lines right next to each other. A clash shows a message naming the files and changes nothing.
- Actions live on the `/docs` page.
- Copies live in Docker's own storage.
- Only the API service can reach real projects.
- The app uses the folder set in `.env` as `PROJECTS_DIR`, suggested value `C:\Users\dejap\projects`.

## Approaches to approving

| Way | Trade-off | Outcome |
|---|---|---|
| Three-way merge in the copy, then apply the result | Follows the clash rule exactly; needs a snapshot of the real files | **Used** |
| Apply the Coder's patch directly | Less code; by default also refuses edits up to 3 lines away | Breaks the clash rule |
| Compare whole files | Simplest; refuses any edit to the same file | Rejected by the user |

## How it works (builder's calls)

**Line endings.** Each copy's `.git/info/attributes` turns off all conversion, so files are copied byte for byte. File permission changes are ignored, because Windows folders report them wrongly inside Docker.

**Making a copy.** Clone, then snapshot the real files as save point 0. The snapshot uses the copy's own git data, so nothing is written to the real project's `.git`. It skips what `.gitignore` and the project's `.git/info/exclude` ignore. The project name and save point 0 are kept in the copy's git data, so there is no database change yet. A copy that fails halfway is deleted.

**Approving.**
1. Commit everything changed in the copy.
2. Snapshot the real files again, and keep that snapshot.
3. Merge the two, starting from save point 0. On a clash, stop.
4. Apply the difference to the real files. Git checks that every change fits before writing any.
5. If writing fails partway, such as when Windows has a file locked, put the touched files back from the snapshot.

Approvals run one at a time. An approved copy cannot be approved again.

**Refused with a clear message:** a name outside the projects folder, a folder without its own `.git` folder, a project with no commits, an unknown copy.

**Other websites.** The app can now change real files, so it refuses requests sent by other websites, and requests that reach it under a name other than `localhost` or `127.0.0.1`.

**Setup.** Add git to the image. Give only the `api` service the projects folder and the new `copies` storage. Compose stops with a clear message if `PROJECTS_DIR` is missing.

## Not in this piece

The Coder editing copies, save points after each step, sending clashes back to the Coder, discarding, deleting old copies, and projects that use submodules or Git LFS.

**Known limit:** files ignored only by the user's computer-wide git settings are copied, because Docker cannot see those settings.

## Testing

- Automatic, offline, using real git on temporary folders: Windows line endings; uncommitted, new, deleted and ignored files; both kinds of clash and a nearby edit that is not one; a write that fails partway; the real `.git` staying unchanged; every refusal above.
- By hand, in Docker, on a practice project in a Windows folder.

## Learned from an experiment on 2026-12-18

- Without turning conversion off, git in Docker reported untouched Windows files as changed.
- With it off, a copy matched the original byte for byte, and approving kept Windows line endings.
- Edits two lines apart merged. Edits on the same or the next line clashed and left the file alone.
- **For piece 5:** `read_file` and `write_file` use Python's text mode, which would turn Windows line endings into Linux ones. The Coder's tools must keep the original endings.
