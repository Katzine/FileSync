using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

namespace MediaDevices.Internal
{
    // Independent snapshots simulate the device changing between requests.
    sealed class MediaDevice
    {
        public readonly Dictionary<string, Item> Items = new Dictionary<string, Item>();
        public readonly List<string> Reads = new List<string>();
        public int FolderWalks, Scans;
        public bool EqualsName(string a, string b) => String.Equals(a, b, StringComparison.OrdinalIgnoreCase);
        public void Add(string id, string parent, string name, bool file = false) =>
            Items[id] = new Item { Id = id, ParentId = parent, Name = name, IsFile = file, Size = 42 };
    }

    sealed class Item
    {
        public const string RootId = "DEVICE";
        public string Id, Name, ParentId, FullName;
        public bool IsFile;
        public ulong Size;
        MediaDevice device;

        public static Item Create(MediaDevice phone, string id, string path)
        {
            phone.Reads.Add(id);
            if (!phone.Items.TryGetValue(id, out var value)) throw new FileNotFoundException(id);
            var item = (Item)value.MemberwiseClone();
            item.device = phone;
            item.FullName = Path.Combine(path ?? "", item.Name);
            return item;
        }
        public static Item FindFolder(MediaDevice phone, string folder)
        {
            phone.FolderWalks++;
            var item = FindItem(phone, folder);
            return item != null && item.IsFile ? null : item;
        }
        public static Item FindItem(MediaDevice phone, string path)
        {
            string parent = RootId;
            var parts = path.Trim('\\').Split('\\');
            for (int i = 0; i < parts.Length; ++i)
            {
                var match = phone.Items.Values.FirstOrDefault(x => x.ParentId == parent && phone.EqualsName(x.Name, parts[i]));
                if (match == null || (match.IsFile && i < parts.Length - 1)) return null;
                parent = match.Id;
            }
            return Create(phone, parent, Path.GetDirectoryName(path));
        }
        public void Rename(string newName) => device.Items[Id].Name = newName;
    }

    static class TransferDirectory
    {
        public struct Child { public string Id, Name; public bool IsFile; }
        public static IEnumerable<Child> Read(MediaDevice phone, Item parent)
        {
            phone.Scans++;
            return phone.Items.Values.Where(i => i.ParentId == parent.Id)
                .Select(i => new Child { Id = i.Id, Name = i.Name, IsFile = i.IsFile });
        }
    }

    static class TransferLookupTests
    {
        const string Folder = @"\Internal\Music\Albums", Target = "song.bin";
        const string Old = ".filesync-old-1234567890abcdef1234567890abcdef.bin";
        const string Pending = ".filesync-abcdef1234567890abcdef1234567890.bin";
        static string PathOf(string name) => Path.Combine(Folder, name);
        static void Check(bool valid, string reason) { if (!valid) throw new Exception(reason); }

        static MediaDevice Phone()
        {
            var p = new MediaDevice();
            p.Add("root", Item.RootId, "Internal");
            p.Add("music", "root", "Music");
            p.Add("album", "music", "Albums");
            p.Add("original", "album", Target, true);
            p.Add("new", "album", Pending, true);
            p.Items["new"].Size = 77;
            return p;
        }
        static void Folders()
        {
            var p = Phone();
            var lookup = new TransferLookup();
            lookup.Folder(p, Folder);
            p.Reads.Clear();
            Check(lookup.Folder(p, Folder).Id == "album" && p.FolderWalks == 1 &&
                p.Reads.SequenceEqual(new[] { "album", "music", "root" }), "Ancestor validation");
            lookup.Reset();
            lookup.Folder(p, Folder);
            lookup.Folder(p, @"\Internal\Music");
            Check(p.FolderWalks == 3, "Reused a folder after reset or changed path");

            foreach (var change in new Action<MediaDevice>[] {
                d => d.Items["album"].Name = "Moved", d => d.Items["album"].IsFile = true,
                d => d.Items["music"].Name = "Other", d => d.Items["music"].IsFile = true,
                d => d.Items["root"].ParentId = "unknown" })
            {
                p = Phone();
                lookup = new TransferLookup();
                lookup.Folder(p, Folder);
                change(p);
                Check(lookup.Folder(p, Folder) == null && p.FolderWalks == 2, "Unvalidated folder hint");
            }
            p = Phone();
            lookup = new TransferLookup();
            lookup.Folder(p, Folder);
            p.Items.Remove("album");
            p.Add("new-album", "music", "Albums");
            Check(lookup.Folder(p, Folder).Id == "new-album" && p.FolderWalks == 2, "Stale folder ID");
            p = Phone();
            lookup = new TransferLookup();
            lookup.Find(p, PathOf(Target), Old);
            p.Add("collision", "album", Old.ToUpperInvariant(), true);
            try { lookup.Rename(p, PathOf(Target), Old); }
            catch (IOException) { Check(p.Scans == 2 && p.Items["original"].Name == Target, "Stale collision"); return; }
            throw new Exception("Ignored a new destination");
        }

        static TransferLookup Publish(MediaDevice p)
        {
            var lookup = new TransferLookup();
            lookup.Rename(p, PathOf(Target), Old);
            // Some phones change WPD IDs when the original is parked.
            p.Add("parked", "album", p.Items["original"].Name, true);
            p.Items.Remove("original");
            lookup.Rename(p, PathOf(Pending), Target);
            Check(p.Scans == 2 && p.Items["new"].Name == Target, "Missing rename or collision check");
            p.Reads.Clear();
            return lookup;
        }

        static void RejectChanged(Action operation, string reason)
        {
            try { operation(); }
            catch (TransferItemChangedException) { return; }
            throw new Exception(reason);
        }

        static void GuardPublish()
        {
            foreach (bool duplicate in new[] { false, true })
            {
                var p = Phone();
                var lookup = new TransferLookup();
                lookup.Rename(p, PathOf(Target), Old);
                if (duplicate) p.Add("duplicate", "album", Old, true);
                else p.Items.Remove("original");
                RejectChanged(() => lookup.Rename(p, PathOf(Pending), Target), "Missing or duplicate rollback");
                Check(p.Items["new"].Name == Pending, "Published without a unique rollback file");
            }
        }

        static void Cleanup()
        {
            var p = Phone();
            var lookup = Publish(p);
            Check(lookup.ForDelete(p, PathOf(Old)).Id == "parked" && p.Scans == 2 &&
                p.Reads.Contains("parked"), "Cleanup did not revalidate the post-rename ID");
            lookup.ForDelete(p, PathOf(Old));
            Check(p.Scans == 3, "Reused cleanup hint");
            p = Phone();
            lookup = Publish(p);
            lookup.ForDelete(p, PathOf(Target));
            Check(p.Scans == 3, "Skipped ordinary delete lookup");
            p = Phone();
            lookup = Publish(p);
            lookup.Reset();
            lookup.ForDelete(p, PathOf(Old));
            Check(p.Scans == 3, "Cleanup hint survived reset");
            foreach (var change in new Action<MediaDevice>[] {
                d => d.Items["parked"].Name = Old.ToUpperInvariant(), d => d.Items["parked"].ParentId = "music",
                d => d.Items["parked"].IsFile = false, d => d.Items["parked"].Size++,
                d => { d.Items.Remove("parked"); d.Add("imposter", "album", Old, true); } })
            {
                p = Phone();
                lookup = Publish(p);
                change(p);
                RejectChanged(() => lookup.ForDelete(p, PathOf(Old)), "Accepted a changed rollback file");
                Check(p.Scans == 2, "Fell back after mismatch");
            }
        }

        static int Main()
        {
            try { Folders(); GuardPublish(); Cleanup(); return 0; }
            catch (Exception error) { Console.Error.WriteLine(error); return 1; }
        }
    }
}
