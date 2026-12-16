# Migration from Windows

Moves a user from an old Windows PC of the domain to an Omarchy Enterprise PC in one step: files, browser bookmarks,
mapped network drives, shared printers, and the list of the programs of the old PC with where each one runs on
Omarchy. A technician starts it; nothing is installed on the old PC and the old PC is only read.

## Before you start

- **The technician** is a domain administrator (or any account with administrator rights on the old PC), signed in
  on the Omarchy PC with a Kerberos ticket (domain sign-in does it). Administrator rights are what Windows itself
  asks to read `C$` and to use WinRM on a PC.
- **The user** has signed in once on the Omarchy PC (the home folder is created at the first sign-in).
- **The old PC** is on and reachable: *File and Printer Sharing* (SMB, port 445) for files and bookmarks;
  *Windows Remote Management* (WinRM, port 5985, `Enable-PSRemoting`) for drives, printers, moved folders and
  programs. Without WinRM the files and bookmarks still move (from `C:\Users\<user>`).
- Packages: `smbclient` (and `cups` for printers); `python-pywinrm` and `python-pykerberos` for WinRM.

## Run it

Control Center → **Domain administration** → **Migration from Windows**: the old PC (e.g. `PC-01`), the user
(`user`, `DOMAIN\user` or `user@domain`), the parts to move. **Preview** shows what would be moved; **Migrate**
moves it (administrator authorization asked once). Command line, as the technician:

    sudo omarchy-enterprise services-apply migrate --from PC-01 --user alice --ccache "$KRB5CCNAME" [--dry-run] \
        [--only files,bookmarks,drives,printers,apps]

## What moves where

| On Windows | On Omarchy |
| --- | --- |
| Desktop, Documents, Pictures, Music, Videos, Downloads | the user's folders of the same kind (e.g. *Documenti*), with subfolders and dates |
| Folders Windows moved (OneDrive, another folder of `C:`) | copied from where they really are |
| Folders redirected to a server (`\\server\…`) | not copied: they are already on the server (listed in the report) |
| Edge, Chrome, Firefox bookmarks | a folder *From Windows (Edge)*… in Chromium/Chrome's bookmark bar (when the browser is closed) and `Bookmarks from Windows.html` in Documents |
| Mapped network drives (`Z:` → `\\server\share`) | bookmarks of the file manager (`smb://server/share`), opened with the user's Kerberos ticket |
| Shared printers (`\\printserver\printer`) and the default one | print queues (`oe-smb://…`) that print through the print server with the Kerberos ticket of whoever prints; generic driver as chosen for Remote Desktop printers (PostScript, PCL or PDF) |
| Installed programs | the report: Wine on Omarchy (catalog), web app (Teams), Windows VM, Linux program, or no match |

**Preview** also shows the size of each folder and the total. Outlook data files (`.pst`, `.ost`) are not copied
unless *Outlook data files* is on (`--outlook`): they are often many GB and the mail stays on the mail server.
While the migration runs, the Control Center shows the current step and the minutes elapsed.

A file never replaces one already on Omarchy: the copy is saved as `name (Windows).ext`. Shortcuts (`.lnk`),
`desktop.ini`, `Thumbs.db` and Office lock files (`~$…`) are skipped. The report is saved in the user's Documents
(`Migration from PC-01.txt`).

## Browser passwords

They are not moved: Edge and Chrome encrypt them on Windows with a key of the user's own sign-in (DPAPI), which
the technician cannot read. The report in Documents tells the user how to move them in two minutes:

1. On the old PC, in Edge: Settings → Profiles → Passwords → ⋯ → **Export passwords** (Chrome: Settings →
   Passwords → Export passwords). The result is a `.csv` file.
2. On Omarchy, in Chromium or Chrome: `chrome://password-manager/settings` → **Import passwords** → the `.csv`.
3. Delete the `.csv` everywhere: it holds the passwords in clear text.

With browser sync (Microsoft or Google account) or a company password manager, signing in there is enough.

## Security

- The old PC is read with the technician's own ticket; the privileged step checks that the ticket file belongs to
  the account that asked for the migration. No password is asked or stored.
- SMB is signed and WinRM messages are encrypted. The WinRM script only reads (the user's registry hive is loaded
  read-only when the user is not signed in, and unloaded at the end).
- Everything is written on Omarchy by a process running **as the user** (never as root into the home folder).
- The system journal records each migration with the technician's uid, the user, the old PC and counts, without
  file names: `journalctl -t omarchy-enterprise-migrate`.

## Limits

- Data in AppData (other programs' settings), Outlook PST files and e-mail are not moved; Outlook data stays in
  Exchange/Microsoft 365.
- Files open on the old PC are copied as last saved; a file locked by Windows is skipped (the report says so).
- Printers print in black and white with the PCL driver; PostScript or PDF give color on printers that read them.
