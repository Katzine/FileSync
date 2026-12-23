using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;

namespace MediaDevices.Internal
{
    // Each upload and rename gets a fresh collision check. Never reuse a
    // previous list of names to decide whether a destination is available.
    internal static class TransferDirectory
    {
        internal struct Child
        {
            internal string Id, Name;
            internal bool IsFile;
        }

        private static PropertyKey objectId = new PropertyKey
        {
            fmtid = WPD.OBJECT_PROPERTIES_V1, pid = (uint)ObjectProperties.Id
        };

        private static readonly IPortableDeviceKeyCollection keys =
            (IPortableDeviceKeyCollection)new PortableDeviceKeyCollection();

        static TransferDirectory()
        {
            keys.Add(ref objectId);
            keys.Add(ref WPD.OBJECT_CONTENT_TYPE);
            keys.Add(ref WPD.OBJECT_NAME);
            keys.Add(ref WPD.OBJECT_ORIGINAL_FILE_NAME);
        }

        private static Child ReadName(string id, IPortableDeviceValues values)
        {
            if (values == null) throw new InvalidDataException("Missing phone file properties");
            values.GetGuidValue(ref WPD.OBJECT_CONTENT_TYPE, out Guid type);
            bool storage = type == WPD.CONTENT_TYPE_FUNCTIONAL_OBJECT;
            string name;
            if (storage) values.GetStringValue(ref WPD.OBJECT_NAME, out name);
            else values.GetStringValue(ref WPD.OBJECT_ORIGINAL_FILE_NAME, out name);
            if (String.IsNullOrEmpty(name)) throw new InvalidDataException("Phone returned an empty name");
            return new Child { Id = id, Name = name, IsFile = !storage && type != WPD.CONTENT_TYPE_FOLDER };
        }

        internal static IEnumerable<Child> Read(MediaDevice device, Item parent)
        {
            device.deviceContent.EnumObjects(0, parent.Id, null, out var enumerator);
            if (enumerator == null) throw new IOException("Cannot check phone folder for existing files");
            string[] ids = new string[256];
            var seen = new HashSet<string>(StringComparer.Ordinal);
            while (true)
            {
                uint count = 0;
                enumerator.Next((uint)ids.Length, ids, ref count);
                if (count == 0) yield break;
                if (count > ids.Length) throw new IOException("Invalid phone folder response");
                for (int i = 0; i < count; i++)
                    if (String.IsNullOrEmpty(ids[i]) || !seen.Add(ids[i]))
                        throw new IOException("Missing or repeated phone object ID");
                List<Child> batch = null;
                if (count >= 16)
                {
                    try
                    {
                        if (device.SupportsBulkNames()) batch = ReadBatch(device, ids, (int)count);
                    }
                    catch (Exception e) when (e is COMException || e is InvalidDataException ||
                                              e is NotSupportedException || e is InvalidCastException ||
                                              e is ArgumentException || e is FileNotFoundException)
                    {
                        // Some drivers advertise bulk reads but omit properties.
                        // Discard the entire batch and read each ID individually.
                        device.supportsBulkNames = false;
                    }
                }
                if (batch != null)
                {
                    foreach (var child in batch) yield return child;
                }
                else
                {
                    for (int i = 0; i < count; i++)
                    {
                        device.deviceProperties.GetValues(ids[i], keys, out var values);
                        if (values == null) throw new IOException("Missing phone file properties");
                        values.GetStringValue(ref objectId, out var id);
                        if (id != ids[i]) throw new IOException("Unexpected phone object ID");
                        yield return ReadName(ids[i], values);
                    }
                }
            }
        }

        private static List<Child> ReadBatch(MediaDevice device, string[] ids, int count)
        {
            var pending = new HashSet<string>(StringComparer.Ordinal);
            var objects = (IPortableDevicePropVariantCollection)new PortableDevicePropVariantCollection();
            for (int i = 0; i < count; i++)
            {
                pending.Add(ids[i]);
                using (var id = PropVariantFacade.StringToPropVariant(ids[i]))
                    objects.Add(ref id.Value);
            }
            var start = Command.Create(WPD.COMMAND_OBJECT_PROPERTIES_BULK_GET_VALUES_BY_OBJECT_LIST_START);
            start.Add(WPD.PROPERTY_OBJECT_PROPERTIES_BULK_OBJECT_IDS, objects);
            start.Add(WPD.PROPERTY_OBJECT_PROPERTIES_BULK_PROPERTY_KEYS, keys);
            if (!start.Send(device.device)) throw new NotSupportedException();
            string context = start.GetString(WPD.PROPERTY_OBJECT_PROPERTIES_BULK_CONTEXT);
            var result = new List<Child>(count);
            try
            {
                while (pending.Count != 0)
                {
                    var next = Command.Create(WPD.COMMAND_OBJECT_PROPERTIES_BULK_GET_VALUES_BY_OBJECT_LIST_NEXT);
                    next.Add(WPD.PROPERTY_OBJECT_PROPERTIES_BULK_CONTEXT, context);
                    if (!next.Send(device.device)) throw new NotSupportedException();
                    var values = next.GetValues(WPD.PROPERTY_OBJECT_PROPERTIES_BULK_VALUES);
                    uint fetched = 0;
                    values?.GetCount(ref fetched);
                    if (fetched == 0 || fetched > pending.Count)
                        throw new InvalidDataException("Incomplete phone folder response");
                    for (uint i = 0; i < fetched; i++)
                    {
                        values.GetAt(i, out var item);
                        if (item == null) throw new InvalidDataException("No properties for phone item");
                        item.GetStringValue(ref objectId, out var id);
                        if (!pending.Remove(id)) throw new InvalidDataException("Unexpected phone object ID");
                        result.Add(ReadName(id, item));
                    }
                }
            }
            finally
            {
                var end = Command.Create(WPD.COMMAND_OBJECT_PROPERTIES_BULK_GET_VALUES_BY_OBJECT_LIST_END);
                end.Add(WPD.PROPERTY_OBJECT_PROPERTIES_BULK_CONTEXT, context);
                if (!end.Send(device.device)) throw new NotSupportedException();
            }
            return result;
        }
    }
}
