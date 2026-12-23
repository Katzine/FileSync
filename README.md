# FileSync

FileSync compares two folders on Windows and lets you review each change before
synchronizing. Either side can be a local folder, a network folder, or a phone
connected for USB file transfer.

## Download for Windows

[Download FileSync 1.0.0 for Windows x64](https://github.com/Katzine/FileSync/releases/download/v1.0.0/FileSync-1.0.0-windows-x64.zip)
or [build from source](#build-and-test).

Extract the entire ZIP into a new folder and open **FileSync.exe**. Keep
the **runtime**, **src**, **assets** and **vendor** folders together. The ZIP
includes Python 3.13 and Tk. Windows needs .NET Framework 4.8.

The Windows binaries are unsigned. To verify the download, compare the
result of this PowerShell command with the [published SHA-256](https://github.com/Katzine/FileSync/releases/download/v1.0.0/FileSync-1.0.0-windows-x64.zip.sha256).

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath .\FileSync-1.0.0-windows-x64.zip
```

The title bar shows the version from **VERSION**. The build also writes it
to the launcher's Windows file properties.

## Compare and review

1. Choose separate folders with **Browse**. The center arrows swap the sides.
2. Choose a comparison method. **Manage exclusions** lets you review the files,
   folders and patterns that FileSync ignores on both sides.
3. Click **Compare**. Files present on only one side initially copy to the other
   side. Existing pairs that differ start at **Skip**. A file and a folder with
   the same path cannot be merged. Their descendants also start at Skip.
4. Double-click **Planned action** to cycle through the available actions.
   Right-click for individual or multi-selection actions. **Open file location**
   asks Explorer to highlight the item on each side where it exists.
5. Review the counts and click **Synchronize**. The confirmation includes new
   items, replacements, deletions and any operations hidden by the filters.
   Each side of **Delete both** counts as one deletion. The changes take effect
   only after you confirm.

**Merge left** copies the entire right file to the left. **Merge right** copies
the left file to the right. This app does not combine the contents of two files
or infer renames and deletions from a history database.

| Control | Scope |
| --- | --- |
| Merge left all / Merge right all | All comparison rows, including hidden ones. Ineligible rows switch to Skip. |
| Skip all | Clears all planned changes, including hidden ones. |
| Delete all | Queues deletion on every existing side of the **visible** rows. Earlier actions on hidden rows stay in the plan. |
| Differences only and Find | Change what is visible. They do not cancel queued changes. Press Ctrl+F to search and Escape in Find to clear. |

To delete just a filtered selection and make no other changes, choose **Skip all**,
filter the list, then choose **Delete all**. Nonempty folders are retained.
Skipping a folder also skips the items beneath it.

## Exclusions

Ctrl-click individual rows or Shift-click a range, then right-click a selected
row and choose **Add to exclude list**. FileSync removes those paths and any
children from the current plan, including queued deletions. Other planned
actions stay in place. Excluding an item leaves the files on disk untouched.

Open **Manage exclusions** beside **Exclude** to search the list, add rules,
double-click a rule to edit it, or select multiple rules and click **Remove**.
Choose **Save changes** to apply your edits or **Cancel** to discard them.
After removing or changing a rule, click **Compare** again to scan previously
excluded paths. FileSync remembers the list when you close the app.

- **Exact path** applies only at the selected location relative to either
  comparison folder. For example, excluding `Album/cover.jpg` leaves
  `Other/cover.jpg` in the comparison. Right-click adds this type of rule.
- **Pattern** matches filenames or relative paths. Use `Thumbs.db` for that
  name in every folder or `*.tmp` for all files ending in .tmp.

Both types ignore case. Excluding a folder excludes its contents. In the
main **Exclude** field, separate rules with semicolons and enclose exact paths
in double quotes. The editor adds those quotes for you.

## Comparison methods

- **Size** is the default. It compares exact byte counts. B, KB, MB and GB are
  display units with decimal multiples of 1,000. The list drops fractional units.
- **Time** shows each file's last modification time in local time. A difference
  of up to two seconds counts as equal. Unavailable times display as Unknown and
  count as different. Some phones change timestamps when copying.
- **Content** compares SHA-256 digests for file pairs of the same size. It can
  distinguish same-size edits. Phone files are downloaded temporarily to the PC.
  Missing files and pairs with different sizes require no content read.

## Transfer and backup options

Fast synchronization is the default. It starts from the reviewed plan without a
second scan or routine hashing. It rejects a short phone download or backup using
the comparison size. A local creation will stop if another file acquired that
name since Compare. Fast synchronization can still overwrite changes made to an
existing file after Compare or miss same-size corruption. Keep the folders idle.

**Verify file contents (slower)** checks selected files against the preview and
uses content hashes during transfer. It is independent of the comparison method.
Choosing Content for comparison alone does not turn on transfer verification.
A size-only preview cannot detect an intervening edit with the same size and time.

**Keep backups** copies existing files before deletion or replacement. Choose a
PC or network folder outside both roots. The default is
%LOCALAPPDATA%\FileSync\Versions. Changing this setting or correcting the backup
folder preserves the reviewed actions. To restore, find the timestamped session
and copy the file from its left or right subfolder back to its original location.
FileSync does not prune backups. With backups off, an overwrite can destroy
the old version as soon as writing starts. The source of a copy remains in place.

### Direct replacement on a Samsung phone

With **Keep backups** and **Verify file contents (slower)** both off, FileSync
can write directly into an existing phone file from the PC. This works in
either pane on supported Samsung USB MTP devices. FileSync checks the phone's
editing commands and matches the selected file, folder and storage before
writing. Large replacements use one edit with consecutive writes of up to
64 MiB each. The 64-bit offsets allow direct edits past 4 GiB. FileSync checks
the final size without downloading the whole file. When the standard size
field cannot represent the length, it asks the phone for the exact 64-bit
size. If the phone cannot provide it before the edit, FileSync uses a staged
upload. New files, phone-to-phone copies, unsupported devices, empty sources
and jobs with either option enabled also use staged uploads.

Direct writes have no rollback copy. Cancel lets the active direct write
finish while bytes are moving, then stops before the next file. If the phone
stops reporting progress for 15 seconds after Cancel, FileSync stops waiting.
If the phone disconnects, the process exits or the write stalls, a file can be
incomplete even if its size looks correct. FileSync checks an uncertain write
against the PC copy by content when possible and never automatically repeats
that write. After an interruption, reconnect and compare by **Content**.
Copy the intact PC file to the phone again if the two differ.

## Connected devices and interruptions

The idle app checks devices every three seconds. New drives and phones appear
under **This PC** on either side. An unrelated device change leaves the review
intact. Unlock a phone and select USB file transfer. Choose its storage, then the
folder. The picker lists subfolders only. You can choose a folder while its
listing is loading. Refresh reloads the current folder.

Phone comparisons and syncs each reuse a helper process. FileSync pins the
Windows device ID for the job. If two phones have the same friendly name,
rename one to disambiguate them. The initial request timeout is 20 seconds for
metadata and up to five minutes for a transfer. The status log shows the
current file's byte progress on long transfers. Each increase resets the
transfer timeout. FileSync still waits for the phone to confirm the operation
before counting the file as complete. After a failed device request, FileSync allows up to
90 seconds to reconnect and checks uncertain results before retrying.

FileSync uses the phone's recommended read and write sizes when available,
including when saving backups. It checks the current folder by following its
ID back to storage and validating each folder name. On compatible phones it
reads names in batches. Every upload and rename gets a fresh collision check,
even with verification off.

A staged phone replacement uses a temporary incoming file. FileSync records the names
in operations.log and renames the old file to a temporary .filesync-old- name
before publishing the incoming file. It removes the old copy after the new name
is acknowledged and any requested verification succeeds. This is a short-term
safeguard, separate from **Keep backups**. Replacing a file needs one extra
rename and one delete compared with adding a file. Keeping backups also reads
the original from the phone onto the PC.

For cleanup FileSync uses the ID of the saved original seen while checking
the incoming file's final name. It confirms the folder, name, type and size
directly instead of listing the folder again. If those details disagree,
FileSync stops and reports the paths for inspection. Reconnecting clears
the remembered IDs.

If the second rename fails or you cancel between renames, FileSync makes a
bounded attempt to restore the original without replacing another file. A
disconnected phone, a verification failure or an interrupted process can leave
temporary files. The error and session log identify the names for recovery.
Before retrying, reconnect, inspect the path and any saved original, and compare
again. FileSync omits its generated phone transfer names from comparisons.
No transfer across the entire folder pair is atomic. Completed operations
remain applied when a later one fails or is cancelled.

The progress report appears below the file list. Scroll back to read earlier
entries in the 500-line status log. The current session writes operations.log
and, when phone requests are made, timings.json. With backups off, logs go to
%LOCALAPPDATA%\FileSync\Logs. The timing lines show MB uploaded and average
MB/s across the session. The rate divides bytes from acknowledged uploads
and direct overwrites by elapsed session time, including renames, backups,
verification and reconnects.
It updates when a phone request completes, at most every five seconds and once
at the end. If the session also downloads files, the rate includes the time
spent downloading. A failed transfer can leave fewer published files than
the uploaded byte count suggests.
Local copies may finish the current file before cancellation takes effect.
Closing during a transfer requests cancellation and exits after the worker stops.

## Implementation

Settings and window placement are saved in %LOCALAPPDATA%\FileSync.
FileSync renders at the display's native resolution and adjusts text and
controls when the main window moves between displays with different scaling.
The launcher uses the bundled interpreter when the **runtime** folder is present.
For source builds, it looks for a per-user Python 3.13 installation with Tk in
%LOCALAPPDATA%\Programs\Python\Python313. You can also run **python .\src\app.py**
with a compatible Python installation after building the helpers.

## Build and test

Start with the [1.0.0 source ZIP](https://github.com/Katzine/FileSync/archive/refs/tags/v1.0.0.zip)
or clone this repository. Run the commands from the extracted project folder.

1. Install Python 3.13 with Tk and make **python** available on PATH.
2. Use the Windows .NET Framework 64-bit C# compiler. For MediaDevices, obtain
   [Microsoft.Net.Compilers.Toolset 4.8.0](https://www.nuget.org/packages/Microsoft.Net.Compilers.Toolset/4.8.0)
   and put the contents of the package's **tasks/net472** directory in
   **tools/roslyn**.
3. Run the build script in PowerShell to build the launcher, Explorer helper,
   phone library and device bridge and run the tests.

```powershell
.\build.ps1
.\FileSync.exe
```

Run **python -m unittest discover -s tests -v** to rerun the tests after a build.
The device tests use simulated responses.

FileSync rejects junctions and symbolic links. It does not preserve NTFS streams,
ACLs or hard-link identity. Scheduled jobs and remote cloud protocols are outside
the scope of this desktop app.

## License

Copyright © 2026 Katzine. FileSync is available under the
[MIT + NO CLAUDE License (MITNC-1.0)](LICENSE.md). Commercial use is permitted
subject to the exclusions and conditions in the license.

The bundled [MediaDevices](https://github.com/Bassman2/MediaDevices) 1.10.0
library retains its [MIT license](vendor/MediaDevicesLicense.txt).
See the [patch notes](vendor-source/MediaDevices/PATCH-NOTES.txt) for local
changes and the upstream version. FileSync is independent of FreeFileSync.

The Windows ZIP includes a private copy of the Python and Tcl/Tk runtime.
The included components retain their own licenses. See **runtime/LICENSE.txt**
and the notices in **runtime** for details.
