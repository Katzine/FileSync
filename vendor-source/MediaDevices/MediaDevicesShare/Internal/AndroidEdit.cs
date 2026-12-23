using System;
using System.Globalization;
using System.IO;
using System.Text;
using System.Runtime.InteropServices;

namespace MediaDevices.Internal
{
    public sealed class PhoneSpaceException : IOException
    {
        internal PhoneSpaceException(string path)
            : base($"Insufficient free space for {path}. The phone file was left unchanged.") { }
    }

    // A WPD object string is not an MTP handle contract. Treat o<hex> as
    // a candidate only, then cross-check native GetObjectInfo up to storage.
    internal struct AndroidObject
    {
        internal uint Storage, Parent, Size;
        internal ushort Format, Protection;
        internal string Name;
        internal bool Directory => Format == 0x3001;

        internal static bool TryId(string id, char prefix, out uint value)
        {
            value = 0;
            return id != null && id.Length >= 2 && id.Length <= 9 && id[0] == prefix &&
                uint.TryParse(id.Substring(1), NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture, out value) &&
                value != 0 && value != uint.MaxValue;
        }

        internal static AndroidObject Parse(byte[] data)
        {
            // MTP ObjectInfo has 52 fixed bytes followed by a counted UTF-16LE name.
            if (data == null || data.Length < 53 || data[52] < 2 || 53 + data[52] * 2 > data.Length ||
                BitConverter.ToUInt16(data, 53 + (data[52] - 1) * 2) != 0)
                throw new InvalidDataException("Invalid phone object information");
            string name;
            try { name = new UnicodeEncoding(false, false, true).GetString(data, 53, (data[52] - 1) * 2); }
            catch (DecoderFallbackException ex) { throw new InvalidDataException("Invalid phone object name", ex); }
            if (name.IndexOfAny(new[] { '\0', '/', '\\' }) >= 0 || name == "." || name == "..")
                throw new InvalidDataException("Invalid phone object name");
            return new AndroidObject {
                Storage = BitConverter.ToUInt32(data, 0), Format = BitConverter.ToUInt16(data, 4),
                Protection = BitConverter.ToUInt16(data, 6), Size = BitConverter.ToUInt32(data, 8),
                Parent = BitConverter.ToUInt32(data, 38), Name = name
            };
        }
    }

    // Samsung USB MTP exposes Android's direct file I/O commands through WPD.
    // Never substitute a delete/create pair if the phone declines the operation.
    internal sealed class AndroidEdit
    {
        private const uint GetObjectInfo = 0x1008, GetObjectPropValue = 0x9803, ObjectSize = 0xDC04,
            SendPartial = 0x95C2,
            Truncate = 0x95C3, BeginEdit = 0x95C4, EndEdit = 0x95C5;
        // Each SendPartial has a 32-bit count, but its offset and the edit are 64-bit.
        private const uint PhaseBytes = 64 * 1024 * 1024;
        private readonly MediaDevice phone;
        private bool enabled;
        private byte[] buffer;

        internal AndroidEdit(MediaDevice device)
        {
            phone = device;
            if (!device.DeviceId.StartsWith(@"\\?\usb#vid_04e8&", StringComparison.OrdinalIgnoreCase) ||
                !String.Equals(device.Manufacturer, "samsung", StringComparison.OrdinalIgnoreCase) ||
                device.Protocol == null || !device.Protocol.StartsWith("MTP", StringComparison.OrdinalIgnoreCase))
                return;
            try
            {
                var query = Command.Create(WPD.COMMAND_MTP_EXT_GET_SUPPORTED_VENDOR_OPCODES);
                if (!query.Send(device.device)) return;
                int mask = 0;
                foreach (var entry in query.GetPropVariants(WPD.PROPERTY_MTP_EXT_VENDOR_OPERATION_CODES))
                {
                    using (entry)
                    {
                        uint op = entry.ToUInt();
                        if (op >= 0x95C1 && op <= EndEdit) mask |= 1 << (int)(op - 0x95C1);
                    }
                }
                enabled = mask == 31;
            }
            catch (Exception e) when (e is COMException || e is InvalidCastException || e is InvalidOperationException)
            {
                enabled = false;
            }
        }

        internal bool TryOverwrite(TransferLookup lookup, string path, FileStream input, ulong expectedSize,
                                   Action<long, long> progress = null)
        {
            if (!enabled || input.Length == 0) return false;
            ulong length = checked((ulong)input.Length);
            var file = lookup.Find(phone, path);
            if (file == null || !file.IsFile || file.Size != expectedSize)
                throw new TransferItemChangedException(path);
            if (!AndroidObject.TryId(file.Id, 'o', out uint handle)) return false;
            AndroidObject before;
            string storageId;
            try
            {
                before = ReadInfo(handle);
                storageId = CheckIdentity(path, file, before);
                // Probe the exact length before modifying anything. ObjectInfo
                // alone cannot distinguish two sizes at or above 0xffffffff.
                if ((expectedSize >= uint.MaxValue || length >= uint.MaxValue) &&
                    ReadSize(handle) != expectedSize) throw new TransferItemChangedException(path);
            }
            catch (Exception e) when (e is COMException || e is InvalidDataException || e is NotSupportedException)
            {
                // Unsupported metadata transport. There has been no edit.
                enabled = false;
                return false;
            }
            if (before.Protection != 0) return false;
            if (length > PhaseBytes && length > expectedSize &&
                !phone.HasRoomForGrowth(storageId, length - expectedSize))
                throw new PhoneSpaceException(path);
            NoData(BeginEdit, handle);
            try
            {
                ulong offset = 0;
                while (offset < length)
                {
                    uint count = (uint)Math.Min(length - offset, PhaseBytes);
                    Write(handle, input, offset, count, progress, (long)length);
                    offset += count;
                }
                // Only shorten the original once every new byte was accepted.
                if (length < expectedSize) NoData(Truncate, handle, (uint)length, (uint)(length >> 32));
            }
            finally { NoData(EndEdit, handle); }
            // Windows' directory cache can report the previous length here.
            var after = ReadInfo(handle);
            if (after.Directory || after.Storage != before.Storage || after.Parent != before.Parent ||
                after.Name != before.Name || after.Size != Math.Min(length, uint.MaxValue) ||
                (length >= uint.MaxValue && ReadSize(handle) != length))
                throw new IOException("Cannot confirm the final phone file");
            return true;
        }

        private string CheckIdentity(string path, Item file, AndroidObject native)
        {
            if (native.Directory || native.Size != Math.Min(file.Size, uint.MaxValue) || native.Name != file.Name)
                throw new TransferItemChangedException(path);
            string folder = Path.GetDirectoryName(path);
            string parentId = file.ParentId;
            uint storage = native.Storage;
            while (!String.IsNullOrEmpty(folder) && folder != @"\")
            {
                if (AndroidObject.TryId(parentId, 's', out uint store))
                {
                    if (store == storage && native.Parent == 0 && Path.GetDirectoryName(folder) == @"\" &&
                        phone.EqualsName(Item.Create(phone, parentId, @"\").Name, Path.GetFileName(folder))) return parentId;
                    break;
                }
                if (!AndroidObject.TryId(parentId, 'o', out uint parent) || parent != native.Parent) break;
                native = ReadInfo(parent);
                var ancestor = Item.Create(phone, parentId, @"\");
                if (ancestor.IsFile || !native.Directory || native.Storage != storage ||
                    native.Name != ancestor.Name || !phone.EqualsName(native.Name, Path.GetFileName(folder))) break;
                folder = Path.GetDirectoryName(folder);
                parentId = ancestor.ParentId;
            }
            throw new TransferItemChangedException(path);
        }

        private static IPortableDeviceValues Request(PropertyKey key, uint opcode = 0, params uint[] args)
        {
            var values = (IPortableDeviceValues)new PortableDeviceValues();
            values.SetGuidValue(ref WPD.PROPERTY_COMMON_COMMAND_CATEGORY, ref key.fmtid);
            values.SetUnsignedIntegerValue(ref WPD.PROPERTY_COMMON_COMMAND_ID, key.pid);
            if (opcode != 0)
            {
                values.SetUnsignedIntegerValue(ref WPD.PROPERTY_MTP_EXT_OPERATION_CODE, opcode);
                var parameters = (IPortableDevicePropVariantCollection)new PortableDevicePropVariantCollection();
                foreach (uint n in args)
                {
                    var p = new PropVariant { vt = PropVariantType.VT_UI4, uintVal = n };
                    parameters.Add(ref p);
                }
                values.SetIPortableDevicePropVariantCollectionValue(ref WPD.PROPERTY_MTP_EXT_OPERATION_PARAMS, parameters);
            }
            return values;
        }

        private IPortableDeviceValues Send(IPortableDeviceValues request, bool checkResponse = false)
        {
            phone.device.SendCommand(0, request, out var reply);
            reply.GetErrorValue(ref WPD.PROPERTY_COMMON_HRESULT, out int code);
            if (code != 0) throw new COMException($"Phone command failed (0x{code:X8})", code);
            if (checkResponse)
            {
                reply.GetUnsignedIntegerValue(ref WPD.PROPERTY_MTP_EXT_RESPONSE_CODE, out uint status);
                if (status != 0x2001) throw new IOException($"Phone refused the MTP command (0x{status:X})");
            }
            return reply;
        }

        private void NoData(uint op, params uint[] args)
            => Send(Request(WPD.COMMAND_MTP_EXT_EXECUTE_COMMAND_WITHOUT_DATA_PHASE, op, args), true);

        private static IPortableDeviceValues WithContext(PropertyKey key, string token)
        {
            var request = Request(key);
            request.SetStringValue(ref WPD.PROPERTY_MTP_EXT_TRANSFER_CONTEXT, token);
            return request;
        }

        private void Finish(string token)
            => Send(WithContext(WPD.COMMAND_MTP_EXT_END_DATA_TRANSFER, token), true);

        private AndroidObject ReadInfo(uint handle)
            => AndroidObject.Parse(ReadMetadata(GetObjectInfo, handle));

        private ulong ReadSize(uint handle)
            => BitConverter.ToUInt64(ReadMetadata(GetObjectPropValue, handle, ObjectSize), 0);

        private byte[] ReadMetadata(uint operation, params uint[] args)
        {
            var start = Send(Request(WPD.COMMAND_MTP_EXT_EXECUTE_COMMAND_WITH_DATA_TO_READ, operation, args));
            start.GetStringValue(ref WPD.PROPERTY_MTP_EXT_TRANSFER_CONTEXT, out string token);
            try
            {
                start.GetUnsignedLargeIntegerValue(ref WPD.PROPERTY_MTP_EXT_TRANSFER_TOTAL_DATA_SIZE, out ulong total);
                if (operation == GetObjectPropValue ? total != 8 : total < 53 || total > 4096)
                    throw new InvalidDataException("Invalid phone metadata length");
                var read = WithContext(WPD.COMMAND_MTP_EXT_READ_DATA, token);
                read.SetUnsignedIntegerValue(ref WPD.PROPERTY_MTP_EXT_TRANSFER_NUM_BYTES_TO_READ, (uint)total);
                byte[] scratch = new byte[(int)total];
                read.SetBufferValue(ref WPD.PROPERTY_MTP_EXT_TRANSFER_DATA, ref scratch[0], (uint)total);
                var reply = Send(read);
                reply.GetUnsignedIntegerValue(ref WPD.PROPERTY_MTP_EXT_TRANSFER_NUM_BYTES_READ, out uint count);
                if (count != total) throw new InvalidDataException("Incomplete phone metadata");
                using (var data = new PropVariantFacade())
                {
                    reply.GetValue(ref WPD.PROPERTY_MTP_EXT_TRANSFER_DATA, out data.Value);
                    if (data.Value.dataVal.cData != count) throw new InvalidDataException("Invalid metadata buffer");
                    var bytes = data.ToByteArray();
                    if (bytes == null || bytes.Length != count) throw new InvalidDataException("Invalid metadata payload");
                    return bytes;
                }
            }
            finally { Finish(token); }
        }

        private void Write(uint handle, Stream source, ulong offset, uint length,
                           Action<long, long> progress, long total)
        {
            var request = Request(WPD.COMMAND_MTP_EXT_EXECUTE_COMMAND_WITH_DATA_TO_WRITE, SendPartial,
                handle, (uint)offset, (uint)(offset >> 32), length);
            request.SetUnsignedLargeIntegerValue(ref WPD.PROPERTY_MTP_EXT_TRANSFER_TOTAL_DATA_SIZE, length);
            var start = Send(request);
            start.GetStringValue(ref WPD.PROPERTY_MTP_EXT_TRANSFER_CONTEXT, out string token);
            try
            {
                start.GetUnsignedIntegerValue(ref WPD.PROPERTY_MTP_EXT_OPTIMAL_TRANSFER_BUFFER_SIZE, out uint hint);
                int chunk = hint >= 65536 && hint <= 1048576 ? (int)hint : 262144;
                if (buffer == null || buffer.Length < chunk) buffer = new byte[chunk];
                uint left = length;
                while (left > 0)
                {
                    int next = (int)Math.Min(left, (uint)chunk);
                    int filled = 0;
                    while (filled < next)
                    {
                        int n = source.Read(buffer, filled, next - filled);
                        if (n == 0) throw new EndOfStreamException("Incomplete overwrite source");
                        filled += n;
                    }
                    var write = WithContext(WPD.COMMAND_MTP_EXT_WRITE_DATA, token);
                    write.SetUnsignedIntegerValue(ref WPD.PROPERTY_MTP_EXT_TRANSFER_NUM_BYTES_TO_WRITE, (uint)next);
                    write.SetBufferValue(ref WPD.PROPERTY_MTP_EXT_TRANSFER_DATA, ref buffer[0], (uint)next);
                    try
                    {
                        var reply = Send(write);
                        reply.GetUnsignedIntegerValue(ref WPD.PROPERTY_MTP_EXT_TRANSFER_NUM_BYTES_WRITTEN, out uint sent);
                        if (sent != next) throw new IOException("Incomplete phone overwrite");
                        left -= sent;
                        progress?.Invoke((long)(offset + (length - left)), total);
                    }
                    finally
                    {
                        // Drop the native copy of this chunk immediately.
                        Marshal.ReleaseComObject(write);
                    }
                }
            }
            finally { Finish(token); }
        }
    }
}
