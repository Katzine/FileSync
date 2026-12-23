using System;
using System.IO;
using System.Text.RegularExpressions;

namespace MediaDevices.Internal
{
    // Retrying by path after an identity mismatch could delete a different file.
    public sealed class TransferItemChangedException : IOException
    {
        internal TransferItemChangedException(string path)
            : base($"Phone replacement file changed. Check {path} before retrying.") { }
    }

    // Owned by one serialized MediaDevice connection. No cached directory listing.
    internal sealed class TransferLookup
    {
        private string folderPath, folderId;
        private Replacement replacement;

        private sealed class Replacement
        {
            internal string Target, OldPath, ParentId, CleanupId;
            internal ulong Size;
        }

        private static readonly Regex OldName = new Regex(@"\A\.filesync-old-[0-9a-f]{32}(?:\.[^./\\]+)?\z");
        private static readonly Regex IncomingName = new Regex(@"\A\.filesync-[0-9a-f]{32}(?:\.[^./\\]+)?\z");

        internal void ClearReplacement() => replacement = null;

        internal void Reset()
        {
            folderPath = folderId = null;
            ClearReplacement();
        }

        // Walk back to DEVICE by ID, verifying every component. FullName alone
        // cannot prove ancestry since Item.Create builds it from the supplied path.
        private Item ReadFolder(MediaDevice device, string path, string id)
        {
            Item folder = null;
            while (!String.IsNullOrEmpty(path) && path != @"\")
            {
                if (String.IsNullOrEmpty(id) || id == Item.RootId) return null;
                string parent = Path.GetDirectoryName(path);
                var current = Item.Create(device, id, String.IsNullOrEmpty(parent) ? @"\" : parent);
                if (current.IsFile || !device.EqualsName(current.Name, Path.GetFileName(path))) return null;
                if (folder == null) folder = current;
                path = parent;
                id = current.ParentId;
            }
            return id == Item.RootId ? folder : null;
        }

        internal Item Folder(MediaDevice device, string folder)
        {
            if (folderId != null && folder == folderPath)
            {
                try
                {
                    var current = ReadFolder(device, folder, folderId);
                    if (current != null) return current;
                }
                catch (FileNotFoundException) { /* Resolve the path again below. */ }
            }
            folderPath = folderId = null;
            var resolved = Item.FindFolder(device, folder);
            if (resolved != null && resolved.Id != Item.RootId)
            {
                folderPath = folder;
                folderId = resolved.Id;
            }
            return resolved;
        }

        internal Item Find(MediaDevice device, string path, string newName = null)
            => Lookup(device, path, newName, null);

        private Item Lookup(MediaDevice device, string path, string newName, Replacement publishing)
        {
            string folder = Path.GetDirectoryName(path);
            if (String.IsNullOrEmpty(folder) || folder == @"\")
            {
                if (newName != null) throw new IOException("Cannot rename phone storage");
                return Item.FindItem(device, path);
            }
            var parent = Folder(device, folder);
            if (parent == null) return null;
            string sourceName = Path.GetFileName(path);
            string oldName = publishing == null ? null : Path.GetFileName(publishing.OldPath);
            string sourceId = null;
            foreach (var child in TransferDirectory.Read(device, parent))
            {
                if (newName != null && device.EqualsName(child.Name, newName))
                    throw new IOException($"Destination already exists: {newName}");
                if (publishing != null && device.EqualsName(child.Name, oldName))
                {
                    if (publishing.CleanupId != null || !child.IsFile || child.Name != oldName)
                        throw new TransferItemChangedException(publishing.OldPath);
                    publishing.CleanupId = child.Id;
                }
                if (!device.EqualsName(child.Name, sourceName)) continue;
                if (newName != null && !child.IsFile) throw new IOException($"Cannot rename a folder: {path}");
                if (sourceId != null) throw new IOException($"Ambiguous file: {path}");
                sourceId = child.Id;
            }
            if (publishing != null && (parent.Id != publishing.ParentId || publishing.CleanupId == null))
                throw new TransferItemChangedException(publishing.OldPath);
            if (sourceId == null) return null;
            var source = Item.Create(device, sourceId, parent.FullName);
            if (source.ParentId != parent.Id || !device.EqualsName(source.Name, sourceName))
                throw new IOException($"Phone file changed during lookup: {path}");
            return source;
        }

        internal void Rename(MediaDevice device, string path, string newName)
        {
            var previous = replacement;
            ClearReplacement();
            string destination = Path.Combine(Path.GetDirectoryName(path) ?? "", newName);
            // A rename can change the phone's object ID. Observe the old copy
            // again in the mandatory collision scan for the incoming file.
            bool publishing = previous != null && previous.CleanupId == null &&
                destination == previous.Target && IncomingName.IsMatch(Path.GetFileName(path));
            var source = Lookup(device, path, newName, publishing ? previous : null);
            if (source == null || !source.IsFile) throw new FileNotFoundException(path);
            source.Rename(newName);
            if (publishing) replacement = previous;
            else if (OldName.IsMatch(newName))
                replacement = new Replacement { Target = path, OldPath = destination,
                    ParentId = source.ParentId, Size = source.Size };
        }

        internal Item ForDelete(MediaDevice device, string path)
        {
            var old = replacement;
            ClearReplacement();
            if (old == null || old.CleanupId == null || path != old.OldPath)
                return Find(device, path);
            var parent = Folder(device, Path.GetDirectoryName(path));
            if (parent == null || parent.Id != old.ParentId) throw new TransferItemChangedException(path);
            Item item;
            try { item = Item.Create(device, old.CleanupId, parent.FullName); }
            catch (FileNotFoundException) { throw new TransferItemChangedException(path); }
            if (!item.IsFile || item.ParentId != parent.Id || item.Name != Path.GetFileName(path) ||
                item.Size != old.Size) throw new TransferItemChangedException(path);
            return item;
        }
    }
}
