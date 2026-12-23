using System;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using MediaDevices.Internal;

internal sealed class FakeStream : IStream
{
    public Action<byte[], int, IntPtr> OnRead;
    public Action<byte[], int, IntPtr> OnWrite;
    public void Read(byte[] buffer, int count, IntPtr length) => OnRead(buffer, count, length);
    public void Write(byte[] buffer, int count, IntPtr length) => OnWrite(buffer, count, length);
    public void Commit(int flags) => throw new NotSupportedException();
    public void CopyTo(IStream dst, long count, IntPtr read, IntPtr written) => throw new NotSupportedException();
    public void Seek(long offset, int origin, IntPtr position) => throw new NotSupportedException();
    public void SetSize(long size) => throw new NotSupportedException();
    public void Stat(out System.Runtime.InteropServices.ComTypes.STATSTG stat, int flags) => throw new NotSupportedException();
    public void Clone(out IStream stream) => throw new NotSupportedException();
    public void LockRegion(long offset, long count, int type) => throw new NotSupportedException();
    public void UnlockRegion(long offset, long count, int type) => throw new NotSupportedException();
    public void Revert() => throw new NotSupportedException();
}

internal static class StreamWrapperTests
{
    sealed class ShortReader : MemoryStream
    {
        public bool FailAfterRead;
        public ShortReader(byte[] bytes) : base(bytes) { }
        public override int Read(byte[] buffer, int offset, int count)
        {
            if (FailAfterRead && Position != 0) throw new IOException("Source read failed");
            return base.Read(buffer, offset, Math.Min(count, 137));
        }
    }

    static void Expect<T>(Action operation, string message) where T : Exception
    {
        try { operation(); }
        catch (T) { return; }
        throw new Exception(message);
    }

    static void Exercise(StreamWrapper stream, FakeStream phone)
    {
        byte[] buf = { 1, 2, 3, 4, 5 };
        phone.OnRead = (data, count, len) => {
            data[0] = 7;
            data[1] = 8;
            Marshal.WriteInt32(len, 2);
        };
        if (stream.Read(buf, 1, 3) != 2 || buf[0] != 1 || buf[1] != 7 || buf[2] != 8 || buf[3] != 4)
            throw new Exception("Short read overwrote bytes outside the returned range");

        // The previous read returned two. Never mistake that stale count for this result.
        phone.OnRead = (data, count, len) => { };
        Expect<IOException>(() => stream.Read(buf, 0, 2), "Read accepted a missing byte count");
        phone.OnRead = (data, count, len) => Marshal.WriteInt32(len, count + 1);
        Expect<IOException>(() => stream.Read(buf, 0, 2), "Read accepted an oversized byte count");
        phone.OnRead = (data, count, len) => { throw new COMException("Phone disconnected"); };
        Expect<COMException>(() => stream.Read(buf, 0, 2), "A disconnected phone appeared to reach EOF");
        phone.OnRead = (data, count, len) => Marshal.WriteInt32(len, 0);
        if (stream.Read(buf, 0, 2) != 0) throw new Exception("Expected normal EOF");

        bool wrote = false;
        phone.OnWrite = (data, count, len) => {
            if (count != 2 || data[0] != 7 || data[1] != 8)
                throw new Exception("Write sent the wrong data");
            Marshal.WriteInt32(len, count);
            wrote = true;
        };
        stream.Write(buf, 1, 2);
        if (!wrote) throw new Exception("Missing write");
        phone.OnWrite = (data, count, len) => { };
        Expect<IOException>(() => stream.Write(buf, 0, 2), "Write accepted a missing byte count");
        phone.OnWrite = (data, count, len) => Marshal.WriteInt32(len, count - 1);
        Expect<IOException>(() => stream.Write(buf, 0, 2), "Partial write succeeded");
        phone.OnWrite = (data, count, len) => { throw new COMException("Phone disconnected"); };
        Expect<COMException>(() => stream.Write(buf, 0, 2), "Write swallowed a disconnect");
    }

    static byte[] CheckUpload(StreamWrapper stream, FakeStream phone, uint hint, int chunk, int size)
    {
        byte[] payload = new byte[size];
        new Random(42).NextBytes(payload);
        int sent = 0;
        byte[] buffer = null;
        phone.OnWrite = (data, count, len) => {
            if (count <= 0 || count != Math.Min(chunk, size - sent))
                throw new Exception("Wrong upload chunk length for hint " + hint);
            if (buffer != null && !ReferenceEquals(data, buffer))
                throw new Exception("Allocated another buffer during upload");
            buffer = data;
            for (int i = 0; i < count; ++i)
                if (data[i] != payload[sent + i]) throw new Exception("Corrupt upload");
            sent += count;
            Marshal.WriteInt32(len, count);
        };
        long progress = 0;
        using (var source = new ShortReader(payload))
            StreamWrapper.CopyUpload(source, stream, hint, accepted => {
                if (accepted <= progress || accepted != sent)
                    throw new Exception("Reported upload bytes before they were accepted");
                progress = accepted;
            });
        if (progress != size) throw new Exception("Incorrect upload progress");
        if (sent != size) throw new Exception("Incomplete upload");
        return buffer;
    }

    static void ExerciseUploads(StreamWrapper stream, FakeStream phone)
    {
        const int s24 = 262144;
        CheckUpload(stream, phone, s24, s24, 0);
        CheckUpload(stream, phone, 65536, 65536, 65536);
        byte[] first = CheckUpload(stream, phone, s24, s24, 2 * s24 + 17);
        byte[] second = CheckUpload(stream, phone, s24, s24, 1);
        if (!ReferenceEquals(first, second)) throw new Exception("Upload buffer not reused");
        CheckUpload(stream, phone, 1048576, 1048576, 1048577);
        CheckUpload(stream, phone, 100001, 100001, 200002);
        foreach (uint hint in new uint[] { 0, 65535, 1048577, uint.MaxValue })
            CheckUpload(stream, phone, hint, 81920, 81921);

        phone.OnWrite = (data, count, len) => { throw new Exception("Sent a failed read"); };
        using (var source = new ShortReader(new byte[256]) { FailAfterRead = true })
            Expect<IOException>(() => StreamWrapper.CopyUpload(source, stream, s24),
                "Upload swallowed a source read failure");
        phone.OnWrite = (data, count, len) => Marshal.WriteInt32(len, count - 1);
        using (var source = new MemoryStream(new byte[128]))
            Expect<IOException>(() => StreamWrapper.CopyUpload(source, stream, s24),
                "Upload ignored a partial write");
    }

    static void ExerciseDownloads(StreamWrapper stream, FakeStream phone)
    {
        byte[] payload = new byte[524305];
        new Random(7).NextBytes(payload);
        byte[] previous = null;
        foreach (uint hint in new uint[] { 262144, 65536, 0, 1048577, uint.MaxValue })
        {
            int chunk = hint == 262144 || hint == 65536 ? (int)hint : 81920;
            int offset = 0;
            phone.OnRead = (buffer, count, len) => {
                if (count != chunk) throw new Exception("Wrong download size");
                if (previous != null && !ReferenceEquals(previous, buffer))
                    throw new Exception("Download buffer was not reused");
                previous = buffer;
                int n = Math.Min(payload.Length - offset, offset == 0 ? 13 : count);
                Array.Copy(payload, offset, buffer, 0, n);
                offset += n;
                Marshal.WriteInt32(len, n);
            };
            using (var output = new MemoryStream())
            {
                long progress = 0;
                StreamWrapper.CopyDownload(stream, output, hint, received => {
                    if (received <= progress || received != output.Length)
                        throw new Exception("Reported download bytes before they were saved");
                    progress = received;
                });
                if (progress != payload.Length) throw new Exception("Incorrect download progress");
                var data = output.ToArray();
                if (data.Length != payload.Length) throw new Exception("Incomplete download");
                for (int i = 0; i < data.Length; ++i)
                    if (data[i] != payload[i]) throw new Exception("Corrupt download");
            }
        }
        phone.OnRead = (buffer, count, len) => { throw new COMException(); };
        Expect<COMException>(() => StreamWrapper.CopyDownload(stream, Stream.Null, 262144),
            "Download swallowed a failed phone read");
    }

    static int Main()
    {
        try
        {
            var phone = new FakeStream();
            using (var stream = new StreamWrapper(phone))
            {
                try
                {
                    Exercise(stream, phone);
                    ExerciseUploads(stream, phone);
                    ExerciseDownloads(stream, phone);
                }
                finally
                {
                    // Detach the managed fake before Dispose calls ReleaseComObject.
                    // Dispose still frees the wrapper's native length buffer.
                    typeof(StreamWrapper).GetField("stream", BindingFlags.NonPublic | BindingFlags.Instance)
                        .SetValue(stream, null);
                }
            }
            return 0;
        }
        catch (Exception error)
        {
            Console.Error.WriteLine(error);
            return 1;
        }
    }
}
