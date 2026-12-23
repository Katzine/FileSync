using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;

namespace MediaDevices.Internal
{
    internal class StreamWrapper : Stream
    {
        private IStream stream;
        private IntPtr pLength;
        private readonly ulong size;

        [ThreadStatic]
        private static byte[] transferBuffer;

        private static int TransferSize(uint hint)
            => hint >= 64 * 1024 && hint <= 1024 * 1024 ? (int)hint : 81920;

        private static byte[] RentBuffer(int chunk)
        {
            byte[] buffer = transferBuffer;
            // A reentrant call on this thread must not overwrite an in-flight chunk.
            transferBuffer = null;
            return buffer != null && buffer.Length >= chunk ? buffer : new byte[chunk];
        }

        internal static void CopyDownload(Stream source, Stream destination, uint optimalReadSize,
                                          Action<long> progress = null)
        {
            int chunk = TransferSize(optimalReadSize);
            byte[] buffer = RentBuffer(chunk);
            try
            {
                // Always read into offset zero so a short WPD read doesn't
                // allocate a second COM buffer to fill the remaining space.
                int read;
                long received = 0;
                while ((read = source.Read(buffer, 0, chunk)) != 0)
                {
                    destination.Write(buffer, 0, read);
                    received += read;
                    progress?.Invoke(received);
                }
            }
            finally
            {
                transferBuffer = buffer;
            }
        }

        internal static void CopyUpload(Stream source, Stream destination, uint optimalWriteSize,
                                        Action<long> progress = null)
        {
            int chunk = TransferSize(optimalWriteSize);
            byte[] buffer = RentBuffer(chunk);
            try
            {
                int filled = 0;
                long sent = 0;
                while (true)
                {
                    int read = source.Read(buffer, filled, chunk - filled);
                    if (read < 0 || read > chunk - filled)
                        throw new IOException("Invalid upload source read length");
                    if (read == 0)
                    {
                        if (filled > 0)
                        {
                            destination.Write(buffer, 0, filled);
                            progress?.Invoke(sent + filled);
                        }
                        return;
                    }
                    filled += read;
                    if (filled == chunk)
                    {
                        destination.Write(buffer, 0, filled);
                        sent += filled;
                        progress?.Invoke(sent);
                        filled = 0;
                    }
                }
            }
            finally
            {
                transferBuffer = buffer;
            }
        }

        private void CheckDisposed()
        {
            if (this.stream == null)
            {
                throw new ObjectDisposedException("StreamWrapper");
            }
        }

        protected override void Dispose(bool disposing)
        {
            if (this.stream != null)
            {
                Marshal.ReleaseComObject(this.stream);
                this.stream = null;
            }
            if (this.pLength != IntPtr.Zero)
            {
                Marshal.FreeHGlobal(this.pLength);
                this.pLength = IntPtr.Zero;
            }
        }

        public StreamWrapper(IStream stream, ulong size = 0)
        {
            this.stream = stream ?? throw new ArgumentNullException(nameof(stream));
            this.pLength = Marshal.AllocHGlobal(16);
            this.size = size;
        }

        public override bool CanRead
        {
            get
            {
                return true;
            }
        }

        public override bool CanSeek
        {
            get
            {
                return false;
            }
        }

        public override bool CanWrite
        {
            get
            {
                return true;
            }
        }

        public override void Flush()
        {
            this.stream.Commit(0);
        }

        public override long Length
        {
            get
            {
                CheckDisposed();
                return (long)this.size;
            }
        }

        public override long Position
        {
            get
            {
                return Seek(0, SeekOrigin.Current);
            }
            set
            {
                Seek(value, SeekOrigin.Begin);
            }
        }

        public override int Read(byte[] buffer, int offset, int count)
        {
            CheckDisposed();

            if (offset < 0 || count < 0 || offset + count > buffer.Length)
            {
                throw new ArgumentOutOfRangeException(nameof(offset));
            }

            byte[] localBuffer = buffer;

            if (offset > 0)
            {
                localBuffer = new byte[count];
            }

            // A disconnected WPD stream must not look like a successful EOF.
            Marshal.WriteInt32(this.pLength, -1);
            this.stream.Read(localBuffer, count, this.pLength);
            int bytesRead = Marshal.ReadInt32(this.pLength);
            if (bytesRead < 0 || bytesRead > count) throw new IOException("Invalid phone read length");
            if (offset > 0) Array.Copy(localBuffer, 0, buffer, offset, bytesRead);
            return bytesRead;
        }

        public override long Seek(long offset, SeekOrigin origin)
        {
            throw new NotImplementedException("Seek not implemented");
        }

        public override void SetLength(long value)
        {
            CheckDisposed();

            stream.SetSize(value);
        }

        public override void Write(byte[] buffer, int offset, int count)
        {
            CheckDisposed();

            if (offset < 0 || count < 0 || offset + count > buffer.Length)
            {
                throw new ArgumentOutOfRangeException(nameof(offset));
            }

            byte[] localBuffer = buffer;

            if (offset > 0)
            {
                localBuffer = new byte[count];
                Array.Copy(buffer, offset, localBuffer, 0, count);
            }

            // workaround for Windows 10 Update 1703 problem 
            // https://social.msdn.microsoft.com/Forums/en-US/7f7a045d-9d9d-4ff4-b8e3-de2d7477a177/windows-10-update-1703-problem-with-wpd-and-mtp?forum=csharpgeneral
            Marshal.WriteInt32(this.pLength, -1);
            stream.Write(localBuffer, count, this.pLength);
            if (Marshal.ReadInt32(this.pLength) != count)
                throw new IOException("Incomplete write to phone");
        }
    }
}
