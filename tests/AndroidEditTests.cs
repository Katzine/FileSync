using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;

namespace MediaDevices.Internal
{
    // In-memory WPD surface. Resolve the production ReleaseComObject call
    // here so no managed fake is handed to the native COM runtime.
    static class Marshal
    {
        public static int ReleaseComObject(object value) { ((IPortableDeviceValues)value).Released = true; return 0; }
    }
    enum PropVariantType { VT_UI4 }
    struct PropVariant
    {
        public PropVariantType vt;
        public uint uintVal;
        public struct Data { public uint cData; }
        public Data dataVal;
        public byte[] Bytes;
    }
    sealed class PropVariantFacade : IDisposable
    {
        public PropVariant Value;
        public uint ToUInt() => Value.uintVal;
        public byte[] ToByteArray() => Value.Bytes;
        public void Dispose() { }
    }
    class IPortableDevicePropVariantCollection : List<uint>
    {
        public void Add(ref PropVariant value) => base.Add(value.uintVal);
    }
    sealed class PortableDevicePropVariantCollection : IPortableDevicePropVariantCollection { }
    class IPortableDeviceValues
    {
        public PropertyKey Command;
        public uint Op, Count, Status = 0x2001, Hint = 65536;
        public ulong Length;
        public string Context;
        public byte[] Data;
        public byte FirstByte;
        public bool Released;
        public IPortableDevicePropVariantCollection Args;
        public void SetGuidValue(ref PropertyKey key, ref Guid category) => Command.fmtid = category;
        public void SetUnsignedIntegerValue(ref PropertyKey key, uint value)
        {
            if (key == WPD.PROPERTY_COMMON_COMMAND_ID) Command.pid = value;
            else if (key == WPD.PROPERTY_MTP_EXT_OPERATION_CODE) Op = value;
            else Count = value;
        }
        public void SetIPortableDevicePropVariantCollectionValue(ref PropertyKey key, IPortableDevicePropVariantCollection args) => Args = args;
        public void SetStringValue(ref PropertyKey key, string token) => Context = token;
        public void SetUnsignedLargeIntegerValue(ref PropertyKey key, ulong length) => Length = length;
        public void SetBufferValue(ref PropertyKey key, ref byte first, uint length)
        {
            if (Count != length) throw new Exception("Wrong buffer length");
            FirstByte = first;
        }
        public void GetErrorValue(ref PropertyKey key, out int code) => code = 0;
        public void GetStringValue(ref PropertyKey key, out string token) => token = Context;
        public void GetUnsignedLargeIntegerValue(ref PropertyKey key, out ulong length) => length = Length;
        public void GetUnsignedIntegerValue(ref PropertyKey key, out uint value) =>
            value = key == WPD.PROPERTY_MTP_EXT_RESPONSE_CODE ? Status :
                key == WPD.PROPERTY_MTP_EXT_OPTIMAL_TRANSFER_BUFFER_SIZE ? Hint : Count;
        public void GetValue(ref PropertyKey key, out PropVariant value) =>
            value = new PropVariant { Bytes = Data, dataVal = new PropVariant.Data { cData = (uint)Data.Length } };
    }
    sealed class PortableDeviceValues : IPortableDeviceValues { }
    sealed class Command
    {
        MediaDevice phone;
        public static Command Create(PropertyKey key) => new Command();
        public bool Send(MediaDevice device) { phone = device; return true; }
        public IEnumerable<PropVariantFacade> GetPropVariants(PropertyKey key)
        {
            for (uint i = 0; i < phone.Capabilities; i++)
                yield return new PropVariantFacade { Value = new PropVariant { uintVal = 0x95C1 + i } };
        }
    }
    sealed class Item
    {
        public string Id = "o2a", Name = "song.bin", ParentId = "o11";
        public ulong Size = 100000;
        public bool IsFile = true;
        public static Item Create(MediaDevice phone, string id, string path) =>
            id == "o11" ? phone.Folder : id == "s10001" ? phone.Storage : throw new Exception("Unknown parent");
    }
    sealed class TransferLookup { public Item Find(MediaDevice phone, string path) => phone.File; }
    sealed class TransferItemChangedException : IOException
    {
        public TransferItemChangedException(string path) : base(path) { }
    }

    sealed class MediaDevice
    {
        public string DeviceId = @"\\?\usb#vid_04e8&pid_test", Manufacturer = "Samsung", Protocol = "MTP";
        public int Capabilities = 5;
        public MediaDevice device => this;
        public bool EqualsName(string a, string b) => String.Equals(a, b, StringComparison.OrdinalIgnoreCase);
        public Item File = new Item();
        public Item Folder = new Item { Name = "Music", ParentId = "s10001", IsFile = false };
        public Item Storage = new Item { Name = "Internal", IsFile = false };
        public byte[] Before = Info("song.bin", 100000), Parent = Info("Music", 0, true), After;
        public bool ShortRead, ShortWrite, RejectFinish, RefuseBegin, RefuseTruncate, RefuseEnd, FailedWrite;
        public readonly List<IPortableDeviceValues> Writes = new List<IPortableDeviceValues>();
        public readonly List<string> Events = new List<string>();
        public const ulong Phase = 64UL << 20;
        public ulong Payload, Acknowledged, FailAt = ulong.MaxValue;
        public byte[] SizeBefore, SizeAfter;
        public int SizeReads, SpaceChecks;
        public bool NoSpace;
        ulong phaseEnd;
        byte[] metadata;
        string context;

        public bool HasRoomForGrowth(string storageId, ulong growth)
        {
            if (storageId != "s10001" || Payload <= File.Size || growth != Payload - File.Size || Events.Contains("begin"))
                throw new Exception("Wrong growth or late free-space check");
            SpaceChecks++;
            return !NoSpace;
        }

        public static byte[] Info(string name, uint size, bool directory = false)
        {
            var bytes = new byte[53 + (name.Length + 1) * 2];
            BitConverter.GetBytes(0x10001).CopyTo(bytes, 0);
            BitConverter.GetBytes((ushort)(directory ? 0x3001 : 0x3000)).CopyTo(bytes, 4);
            BitConverter.GetBytes(size).CopyTo(bytes, 8);
            BitConverter.GetBytes(directory ? 0 : 0x11).CopyTo(bytes, 38);
            bytes[52] = (byte)(name.Length + 1);
            Encoding.Unicode.GetBytes(name).CopyTo(bytes, 53);
            return bytes;
        }

        public void SendCommand(int flags, IPortableDeviceValues request, out IPortableDeviceValues reply)
        {
            reply = new PortableDeviceValues();
            if (request.Context != context) throw new Exception("Unclosed transfer or wrong context");
            var cmd = request.Command;
            if (cmd == WPD.COMMAND_MTP_EXT_EXECUTE_COMMAND_WITH_DATA_TO_READ)
            {
                bool after = Events.Contains("end");
                if (request.Op == 0x9803)
                {
                    if (!request.Args.SequenceEqual(new uint[] { 0x2a, 0xDC04 }) ||
                        SizeReads++ != (after ? 1 : 0) || (!after && Events.Contains("begin")))
                        throw new Exception("Wrong size query, count or ordering");
                    metadata = after ? SizeAfter : SizeBefore;
                    if (metadata == null) throw new COMException("Missing size property");
                }
                else
                {
                    if (request.Op != 0x1008) throw new Exception("Expected GetObjectInfo");
                    uint handle = request.Args.Single();
                    metadata = handle == 0x11 ? Parent : handle == 0x2a ?
                        (after ? After : Before) : throw new Exception("Wrong object handle");
                }
                reply.Context = context = "metadata";
                reply.Length = (ulong)metadata.Length;
            }
            else if (cmd == WPD.COMMAND_MTP_EXT_READ_DATA)
            {
                reply.Data = metadata;
                reply.Count = request.Count - (ShortRead ? 1u : 0u);
            }
            else if (cmd == WPD.COMMAND_MTP_EXT_EXECUTE_COMMAND_WITHOUT_DATA_PHASE)
            {
                if (request.Args[0] != 0x2a) throw new Exception("Edited wrong handle");
                switch (request.Op)
                {
                    case 0x95C4: Events.Add("begin"); if (RefuseBegin) reply.Status = 0x2002; break;
                    case 0x95C3:
                        ulong length = ((ulong)request.Args[2] << 32) | request.Args[1];
                        if (request.Args.Count != 3 || length != Acknowledged || Events.Last() != "finish")
                            throw new Exception("Wrong truncate length or timing");
                        Events.Add("truncate-" + length);
                        if (RefuseTruncate) reply.Status = 0x2002;
                        break;
                    case 0x95C5:
                        Events.Add("end");
                        if (RefuseEnd) reply.Status = 0x2002;
                        break;
                    default: throw new Exception("Unexpected edit command");
                }
            }
            else if (cmd == WPD.COMMAND_MTP_EXT_EXECUTE_COMMAND_WITH_DATA_TO_WRITE)
            {
                ulong offset = ((ulong)request.Args[2] << 32) | request.Args[1];
                if (request.Op != 0x95C2 || request.Args.Count != 4 || request.Args[0] != 0x2a ||
                    request.Args[3] != request.Length || offset != Acknowledged || offset != phaseEnd ||
                    (Payload != 0 && request.Length != Math.Min(Phase, Payload - offset)))
                    throw new Exception("Invalid SendPartial offset, byte count or handle");
                phaseEnd = offset + request.Length;
                if (Payload != 0) reply.Hint = 1 << 20;
                reply.Context = context = "payload";
                Events.Add("send-" + request.Length);
            }
            else if (cmd == WPD.COMMAND_MTP_EXT_WRITE_DATA)
            {
                if (request.Count == 0 || Acknowledged + request.Count > phaseEnd)
                    throw new Exception("Chunk outside declared data phase");
                if (Payload != 0 && request.FirstByte != (byte)(Acknowledged >> 20))
                    throw new Exception("Source bytes out of order");
                Writes.Add(request);
                Events.Add("write-" + request.Count);
                if (FailedWrite) throw new COMException("Write disconnected");
                reply.Count = request.Count - (ShortWrite || Acknowledged == FailAt ? 1u : 0u);
                if (reply.Count == request.Count) Acknowledged += reply.Count;
            }
            else if (cmd == WPD.COMMAND_MTP_EXT_END_DATA_TRANSFER)
            {
                if (context == "payload")
                {
                    Events.Add("finish");
                    if (RejectFinish) reply.Status = 0x2002;
                }
                context = null;
            }
            else throw new Exception("Unexpected WPD command");
        }

        public void CheckClosed()
        {
            if (context != null || Writes.Any(w => !w.Released))
                throw new Exception("Unclosed data phase or leaked chunk");
        }

        public void Expect(string sequence)
        {
            string actual = String.Join(",", Events);
            CheckClosed();
            if (sequence != actual) throw new Exception("Wrong sequence: " + actual + " expected " + sequence);
        }
    }

    static class AndroidEditTests
    {
        const string Target = @"\Internal\Music\song.bin";
        const string Short = "begin,send-65543,write-65536,write-7,finish,truncate-65543,end";
        static void Expect<T>(Action operation) where T : Exception
        {
            try { operation(); }
            catch (T) { return; }
            throw new Exception("Expected " + typeof(T).Name);
        }

        static bool Edit(MediaDevice phone, int length = 65543, int offset = 0)
        {
            byte[] bytes = new byte[length];
            if (length > 65536) { bytes[0] = 5; bytes[65536] = 77; }
            File.WriteAllBytes("input.bin", bytes);
            using (var input = File.OpenRead("input.bin"))
            {
                input.Position = offset;
                if (phone.After == null) phone.After = MediaDevice.Info("song.bin", (uint)length);
                return new AndroidEdit(phone).TryOverwrite(new TransferLookup(), Target, input, 100000);
            }
        }

        static void Metadata()
        {
            foreach (var id in new[] { null, "", "o", "o0", "offffffff", "s2a", "o123456789", "o 1", "o+1", "o0x1", "oGG" })
                if (AndroidObject.TryId(id, 'o', out _)) throw new Exception("Accepted invalid ID " + id);
            if (!AndroidObject.TryId("o0000002A", 'o', out uint valid) || valid != 42)
                throw new Exception("Rejected valid handle");
            var good = AndroidObject.Parse(MediaDevice.Info("A\U0001F3B5.mp3", 65539));
            if (good.Name != "A\U0001F3B5.mp3" || good.Directory || good.Parent != 17 || good.Size != 65539 || good.Storage != 65537)
                throw new Exception("Misread native metadata");
            var broken = MediaDevice.Info("song.bin", 100000);
            broken[broken.Length - 1] = 1;
            foreach (var data in new[] { null, new byte[52], new byte[53], broken,
                MediaDevice.Info("a", 1).Take(56).ToArray(), MediaDevice.Info(".", 1), MediaDevice.Info("..", 1),
                MediaDevice.Info("a\0b", 1), MediaDevice.Info("a/b", 1), MediaDevice.Info(@"a\b", 1) })
                Expect<InvalidDataException>(() => AndroidObject.Parse(data));
            foreach (var phone in new[] {
                new MediaDevice { Capabilities = 4 }, new MediaDevice { DeviceId = "other" },
                new MediaDevice { Before = broken }, new MediaDevice { ShortRead = true },
                new MediaDevice { Before = new byte[4097] }, new MediaDevice { File = new Item { Id = "o0" } } })
            {
                if (Edit(phone)) throw new Exception("Expected unsupported edit");
                phone.Expect("");
            }
            var locked = new MediaDevice();
            locked.Before[6] = 1;
            if (Edit(locked)) throw new Exception("Edited protected object");
            locked.Expect("");
            var badName = new MediaDevice();
            badName.Before[54] = 0xd8; // Unpaired UTF-16 high surrogate.
            Expect<InvalidDataException>(() => AndroidObject.Parse(badName.Before));
            if (Edit(badName)) throw new Exception("Edited malformed object");
            badName.Expect("");
            var empty = new MediaDevice();
            if (Edit(empty, 0)) throw new Exception("Edited empty source");
            empty.Expect("");
        }

        static void Identity()
        {
            foreach (var change in new Action<MediaDevice>[] {
                p => p.File.Size++, p => p.File.IsFile = false, p => p.File.Name = "other",
                p => p.Before[8]++, p => p.Before[38]++, p => p.Before[4] = 1,
                p => p.Parent[0]++, p => p.Parent[4] = 0, p => p.Parent[38]++,
                p => p.Folder.Name = "Other", p => p.Folder.ParentId = "s10002",
                p => p.Storage.Name = "Other" })
            {
                var phone = new MediaDevice();
                change(phone);
                Expect<TransferItemChangedException>(() => Edit(phone));
                phone.Expect("");
            }
            foreach (int index in new[] { 0, 4, 8, 38, 53 })
            {
                var phone = new MediaDevice { After = MediaDevice.Info("song.bin", 65543) };
                phone.After[index]++;
                Expect<IOException>(() => Edit(phone));
                phone.Expect(Short);
            }
        }

        static void Transfers()
        {
            var phone = new MediaDevice();
            if (!Edit(phone)) throw new Exception("Failed supported edit");
            phone.Expect(Short);
            if (!phone.Writes.Select(w => w.FirstByte).SequenceEqual(new byte[] { 5, 77 }))
                throw new Exception("Wrote the wrong chunk");
            phone = new MediaDevice();
            if (!Edit(phone, 100001)) throw new Exception("Failed larger replacement");
            phone.Expect("begin,send-100001,write-65536,write-34465,finish,end");
            phone = new MediaDevice { RefuseBegin = true };
            Expect<IOException>(() => Edit(phone));
            phone.Expect("begin");
            phone = new MediaDevice { ShortWrite = true };
            Expect<IOException>(() => Edit(phone));
            phone.Expect("begin,send-65543,write-65536,finish,end");
            phone = new MediaDevice { RejectFinish = true };
            Expect<IOException>(() => Edit(phone));
            phone.Expect("begin,send-65543,write-65536,write-7,finish,end");
            phone = new MediaDevice { FailedWrite = true };
            Expect<COMException>(() => Edit(phone));
            phone.Expect("begin,send-65543,write-65536,finish,end");
            foreach (var refusal in new[] { new MediaDevice { RefuseTruncate = true }, new MediaDevice { RefuseEnd = true } })
            {
                Expect<IOException>(() => Edit(refusal));
                refusal.Expect(Short);
            }
            phone = new MediaDevice();
            Expect<EndOfStreamException>(() => Edit(phone, 65543, 1));
            phone.Expect("begin,send-65543,write-65536,finish,end");
        }

        // FileStream is the production API. Its backing file stays empty; the
        // fake driver samples only the first byte of each virtual chunk.
        sealed class VirtualFile : FileStream
        {
            public VirtualFile(ulong length) : base("virtual.bin", FileMode.Create) { Length = (long)length; }
            public override long Length { get; }
            public override long Position { get; set; }
            public override int Read(byte[] buffer, int offset, int count)
            {
                int n = (int)Math.Min(count, Length - Position);
                if (n > 0) buffer[offset] = (byte)(Position >> 20);
                Position += n;
                return n;
            }
        }

        static MediaDevice Large(ulong original, ulong replacement)
        {
            return new MediaDevice {
                File = new Item { Size = original }, Payload = replacement,
                Before = MediaDevice.Info("song.bin", (uint)Math.Min(original, uint.MaxValue)),
                After = MediaDevice.Info("song.bin", (uint)Math.Min(replacement, uint.MaxValue)),
                SizeBefore = BitConverter.GetBytes(original), SizeAfter = BitConverter.GetBytes(replacement)
            };
        }

        static bool RunLarge(MediaDevice phone, bool interrupt = false)
        {
            using (var input = new VirtualFile(phone.Payload))
            {
                int reports = 0;
                long previous = 0;
                Action<long,long> progress = (done, total) => {
                    if (total != input.Length || done <= previous || done > total ||
                        (ulong)done != phone.Acknowledged || ++reports != phone.Writes.Count)
                        throw new Exception("Incorrect cumulative progress");
                    previous = done;
                    if (interrupt && (ulong)done > MediaDevice.Phase) throw new OperationCanceledException();
                };
                try
                {
                    bool ok = new AndroidEdit(phone).TryOverwrite(new TransferLookup(), Target, input, phone.File.Size, progress);
                    if (ok && (previous != input.Length || input.Position != input.Length))
                        throw new Exception("Incomplete large edit");
                    return ok;
                }
                finally
                {
                    if ((ulong)previous != phone.Acknowledged) throw new Exception("Missing progress");
                    phone.CheckClosed();
                }
            }
        }

        static void LargeTransfers()
        {
            const ulong limit = 256UL << 20, fourGiB = 1UL << 32;
            foreach (var phone in new[] {
                Large(42, limit - 1), Large(42, limit), Large(42, limit + 1), Large(42, fourGiB - 2),
                Large(42, fourGiB - 1), Large(fourGiB, fourGiB), Large(42, fourGiB + 1),
                Large(fourGiB + 1, 17), Large(fourGiB * 2, fourGiB + MediaDevice.Phase + 93) })
            {
                if (!RunLarge(phone)) throw new Exception("Unexpected large edit fallback");
                int phases = (int)((phone.Payload + MediaDevice.Phase - 1) / MediaDevice.Phase);
                int queries = (Math.Max(phone.Payload, phone.File.Size) >= uint.MaxValue ? 1 : 0)
                    + (phone.Payload >= uint.MaxValue ? 1 : 0);
                bool shrinking = phone.Payload < phone.File.Size;
                if (phone.SizeReads != queries ||
                    phone.SpaceChecks != (phone.Payload > MediaDevice.Phase && phone.Payload > phone.File.Size ? 1 : 0) ||
                    phone.Events.Count(e => e == "finish") != phases ||
                    phone.Events.Count(e => e.StartsWith("truncate-")) != (shrinking ? 1 : 0) ||
                    phone.Events.Count(e => e == "begin") != 1 || phone.Events.Count(e => e == "end") != 1 ||
                    phone.Events.First() != "begin" || phone.Events.Last() != "end")
                    throw new Exception("Wrong edit or metadata sequence at " + phone.Payload);
            }

            var late = Large(fourGiB * 2, fourGiB + 99);
            late.FailAt = fourGiB;
            Expect<IOException>(() => RunLarge(late));
            if (late.Acknowledged != fourGiB || late.Events.Any(e => e.StartsWith("truncate-")) ||
                late.Events.Count(e => e == "end") != 1 || late.Events.Last() != "end" ||
                late.Events[late.Events.Count - 2] != "finish")
                throw new Exception("Incorrect cleanup after a failure above 4 GiB");

            var cancelled = Large(limit + 100, limit + 1);
            Expect<OperationCanceledException>(() => RunLarge(cancelled, true));
            if (cancelled.Events.Any(e => e.StartsWith("truncate-")) ||
                cancelled.Events.Count(e => e == "finish") != 2 || cancelled.Events.Last() != "end")
                throw new Exception("Incorrect cleanup after cancellation");

            var full = Large(42, limit + 1);
            full.NoSpace = true;
            Expect<IOException>(() => RunLarge(full));
            full.Expect("");
            foreach (var bad in new[] { null, new byte[7], new byte[9] })
            {
                var phone = Large(fourGiB, 17);
                phone.SizeBefore = bad;
                if (RunLarge(phone)) throw new Exception("Accepted missing or malformed object size");
                phone.Expect("");
            }
            var changed = Large(fourGiB + 42, 17);
            changed.SizeBefore = BitConverter.GetBytes(fourGiB * 2 + 42);
            Expect<TransferItemChangedException>(() => RunLarge(changed));
            changed.Expect("");
            var wrong = Large(42, fourGiB + 17);
            wrong.SizeAfter = BitConverter.GetBytes(fourGiB * 2 + 17);
            Expect<IOException>(() => RunLarge(wrong));
            if (wrong.Events.Last() != "end" || wrong.SizeReads != 2)
                throw new Exception("Missing exact final size check");
            var incomplete = Large(42, fourGiB + 1);
            incomplete.SizeAfter = new byte[7];
            Expect<InvalidDataException>(() => RunLarge(incomplete));
            if (incomplete.Events.Last() != "end" || incomplete.SizeReads != 2)
                throw new Exception("Missing post-edit size property accepted");
        }

        static int Main()
        {
            try { Metadata(); Identity(); Transfers(); LargeTransfers(); return 0; }
            catch (Exception error) { Console.Error.WriteLine(error); return 1; }
        }
    }
}
