using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;

namespace MediaDevices.Internal
{
    // Only the managed surface used by TransferDirectory. No COM activation.
    sealed class Item { public string Id => "parent"; }
    class IPortableDeviceKeyCollection { public void Add(ref PropertyKey key) { } }
    sealed class PortableDeviceKeyCollection : IPortableDeviceKeyCollection { }
    class IPortableDevicePropVariantCollection : List<string>
    {
        public void Add(ref string id) => base.Add(id);
    }
    sealed class PortableDevicePropVariantCollection : IPortableDevicePropVariantCollection { }
    sealed class PropVariantFacade : IDisposable
    {
        public string Value;
        public static PropVariantFacade StringToPropVariant(string id) => new PropVariantFacade { Value = id };
        public void Dispose() { }
    }

    sealed class IPortableDeviceValues
    {
        readonly string id;
        readonly string name;
        public IPortableDeviceValues(string id, string prefix) { this.id = id; name = prefix + id; }
        public void GetGuidValue(ref PropertyKey key, out Guid type) =>
            type = id == "0" ? WPD.CONTENT_TYPE_FOLDER : WPD.CONTENT_TYPE_AUDIO;
        public void GetStringValue(ref PropertyKey key, out string value) =>
            value = key.pid == (uint)ObjectProperties.Id ? id : name;
    }

    sealed class Batch
    {
        readonly string[] ids;
        public Batch(string[] ids) { this.ids = ids; }
        public void GetCount(ref uint count) => count = (uint)ids.Length;
        public void GetAt(uint index, out IPortableDeviceValues values) =>
            values = new IPortableDeviceValues(ids[index], "bulk-");
    }

    sealed class MediaDevice
    {
        readonly Queue<string[]> pages;
        public string[] Page;
        public readonly Queue<string[]> Responses = new Queue<string[]>();
        public readonly List<string> Reads = new List<string>();
        public Func<string, IPortableDeviceValues> Lookup = id => new IPortableDeviceValues(id, "single-");
        public int Starts, Ends;
        public bool? supportsBulkNames;
        public bool SupportsBulkNames() => supportsBulkNames ?? true;
        public MediaDevice device => this;
        public MediaDevice deviceContent => this;
        public MediaDevice deviceProperties => this;
        public MediaDevice(params string[][] pages) { this.pages = new Queue<string[]>(pages); }
        public void EnumObjects(int flags, string parent, object filter, out MediaDevice reader) => reader = this;
        public void Next(uint size, string[] ids, ref uint count)
        {
            Page = pages.Count == 0 ? Array.Empty<string>() : pages.Dequeue();
            count = (uint)Page.Length;
            if (count <= size) Page.CopyTo(ids, 0);
        }
        public void GetValues(string id, IPortableDeviceKeyCollection keys, out IPortableDeviceValues values)
        {
            if (Starts != Ends) throw new Exception("Fallback started before END");
            Reads.Add(id);
            values = Lookup(id);
        }
        public TransferDirectory.Child[] Read() => TransferDirectory.Read(this, new Item()).ToArray();
    }

    sealed class Command
    {
        PropertyKey operation;
        string context;
        IPortableDevicePropVariantCollection requested;
        MediaDevice phone;
        public static Command Create(PropertyKey key) => new Command { operation = key };
        public void Add(PropertyKey key, object value)
        {
            if (key == WPD.PROPERTY_OBJECT_PROPERTIES_BULK_OBJECT_IDS)
                requested = (IPortableDevicePropVariantCollection)value;
            if (key == WPD.PROPERTY_OBJECT_PROPERTIES_BULK_CONTEXT) context = (string)value;
        }
        public bool Send(MediaDevice device)
        {
            phone = device;
            if (operation == WPD.COMMAND_OBJECT_PROPERTIES_BULK_GET_VALUES_BY_OBJECT_LIST_START)
            {
                if (requested == null || !requested.SequenceEqual(phone.Page) || phone.Starts != phone.Ends)
                    throw new Exception("Invalid START or incorrect requested IDs");
                phone.Starts++;
            }
            else if (context != "token" || phone.Starts != phone.Ends + 1)
                throw new Exception("Invalid bulk operation context");
            else if (operation == WPD.COMMAND_OBJECT_PROPERTIES_BULK_GET_VALUES_BY_OBJECT_LIST_END)
                phone.Ends++;
            else if (operation != WPD.COMMAND_OBJECT_PROPERTIES_BULK_GET_VALUES_BY_OBJECT_LIST_NEXT)
                throw new Exception("Unexpected command");
            return true;
        }
        public string GetString(PropertyKey key) => "token";
        public Batch GetValues(PropertyKey key)
        {
            var response = phone.Responses.Dequeue();
            if (response == null) throw new COMException("Failed NEXT");
            return new Batch(response);
        }
    }

    static class TransferDirectoryTests
    {
        static readonly string[] Ids = Enumerable.Range(0, 16).Select(i => i.ToString()).ToArray();

        static void Reject(MediaDevice phone, string reason)
        {
            try { phone.Read(); }
            catch (IOException) { return; }
            throw new Exception("Accepted " + reason);
        }

        static void Success()
        {
            var phone = new MediaDevice(Ids, new[] { "tail" });
            phone.Responses.Enqueue(Ids.Skip(8).Reverse().ToArray());
            phone.Responses.Enqueue(Ids.Take(8).Reverse().ToArray());
            var rows = phone.Read().ToDictionary(x => x.Id);
            if (phone.Starts != 1 || phone.Ends != 1 || rows.Count != 17 ||
                !phone.Reads.SequenceEqual(new[] { "tail" }) || rows["tail"].Name != "single-tail")
                throw new Exception("Failed bulk or final small page");
            foreach (var id in Ids)
                if (rows[id].Name != "bulk-" + id || rows[id].IsFile != (id != "0"))
                    throw new Exception("Misidentified an out-of-order object");
        }

        static void Fallback(string reason, params string[][] responses)
        {
            var next = Ids.Select(id => "next-" + id).ToArray();
            var phone = new MediaDevice(Ids, next);
            foreach (var response in responses) phone.Responses.Enqueue(response);
            var rows = phone.Read();
            if (phone.Starts != 1 || phone.Ends != 1 || phone.supportsBulkNames != false ||
                !phone.Reads.SequenceEqual(Ids.Concat(next)) ||
                !rows.Select(row => row.Name).SequenceEqual(Ids.Concat(next).Select(id => "single-" + id)))
                throw new Exception("Incomplete fallback after " + reason);
        }

        static int Main()
        {
            try
            {
                Success();
                Reject(new MediaDevice(new[] { "a", null }), "missing ID");
                Reject(new MediaDevice(new[] { "a", "a" }), "duplicate in one page");
                Reject(new MediaDevice(Ids.Concat(new[] { "0" }).ToArray()), "duplicate in a bulk page");
                Reject(new MediaDevice(new[] { "a", "b" }, new[] { "b" }), "duplicate across pages");
                Reject(new MediaDevice(new string[257]), "oversized page");
                Fallback("partial response", Ids.Take(5).ToArray(), Array.Empty<string>());
                Fallback("extra ID", Ids.Concat(new[] { "extra" }).ToArray());
                Fallback("foreign ID", Ids.Skip(1).Concat(new[] { "foreign" }).ToArray());
                Fallback("duplicate ID", Ids.Take(8).ToArray(), Ids.Take(8).ToArray());
                Fallback("missing ID", new string[] { null });
                Fallback("NEXT failure", Ids.Take(5).ToArray(), null);
                var phone = new MediaDevice(Ids) { Lookup = id => throw new FileNotFoundException(id) };
                phone.Responses.Enqueue(Array.Empty<string>());
                Reject(phone, "unreadable fallback item");
                if (phone.Ends != 1) throw new Exception("Missing END");
                Reject(new MediaDevice(new[] { "a" }) { Lookup = id => null }, "null properties");
                Reject(new MediaDevice(new[] { "a" }) {
                    Lookup = id => new IPortableDeviceValues("other", "wrong-")
                }, "mismatched single ID");
                return 0;
            }
            catch (Exception error)
            {
                Console.Error.WriteLine(error);
                return 1;
            }
        }
    }
}
