// SPDX-License-Identifier: MIT
//! Built as an example in the pinned IronRDP workspace to keep its lockfile intact.
#![allow(unused_crate_dependencies, reason = "The example shares the upstream server crate's dependencies")]

use std::{
    error::Error,
    fs::File,
    future::pending,
    io::{self, Read as _, Write as _},
    net::{Ipv4Addr, SocketAddr, TcpStream},
    num::{NonZeroU16, NonZeroUsize},
    os::fd::{FromRawFd as _, OwnedFd, RawFd},
    os::unix::net::UnixStream,
    path::Path,
    pin::Pin,
    process::ExitCode,
    sync::{
        Arc, Mutex,
        atomic::{AtomicBool, AtomicU64, Ordering},
    },
    task::{Context, Poll},
    time::{Duration, Instant},
};

use bytes::Bytes;
use ironrdp_acceptor::CredentialOrigin;
use ironrdp_connector::{ConnectorErrorKind, sspi};
use ironrdp_server::{
    BitmapUpdate, BoundConnection, ConnectionBinder, CredentialDecision, CredentialValidationError,
    CredentialValidator, Credentials, DesktopSize, DisplayContext, DisplayUpdate, KeyboardEvent,
    MouseEvent, PixelFormat, RdpServer, RdpServerDisplay, RdpServerDisplayUpdates,
    RdpServerInputHandler, ServerError, ServerErrorExt as _, ServerErrorKind, ServerResult,
    TlsIdentityCtx,
};
use tokio::io::{AsyncRead, AsyncReadExt as _, AsyncWrite, AsyncWriteExt as _, ReadBuf};
use tokio_rustls::{TlsAcceptor, rustls::{ServerConfig, crypto::aws_lc_rs}};

mod oe_lab_frame;
mod oe_desktop_input;
use oe_desktop_input::DesktopInput;
use oe_lab_frame::{Profile, STREAM_HEADER, STREAM_METADATA, monotonic_ns, stream_layout};

const WIDTH: u16 = Profile::DEFAULT.width;
const HEIGHT: u16 = Profile::DEFAULT.height;
const STRIDE: usize = WIDTH as usize * 4;
const FRAME_SIZE: usize = STRIDE * HEIGHT as usize;
const HEADER_SIZE: usize = 20;
const FRAME_SEQUENCE: u64 = 1;
const ENDPOINT: SocketAddr = SocketAddr::new(std::net::IpAddr::V4(Ipv4Addr::LOCALHOST), 13389);
const CONNECTION_TIMEOUT: Duration = Duration::from_secs(9);
const LAB_USER: &str = "oe-lab";

fn load_frame(path: &str) -> io::Result<Bytes> {
    let mut wire = Vec::new();
    File::open(path)?
        .take((HEADER_SIZE + FRAME_SIZE + 1) as u64)
        .read_to_end(&mut wire)?;
    decode_frame(wire)
}

fn decode_frame(wire: Vec<u8>) -> io::Result<Bytes> {
    if wire.len() != HEADER_SIZE + FRAME_SIZE
        || &wire[..4] != b"OER1"
        || wire[4..6] != WIDTH.to_le_bytes()
        || wire[6..8] != HEIGHT.to_le_bytes()
        || wire[8..12] != (STRIDE as u32).to_le_bytes()
        || wire[12..20] != FRAME_SEQUENCE.to_le_bytes()
    {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "invalid OE-LAB frame"));
    }
    Ok(Bytes::from(wire).slice(HEADER_SIZE..))
}

const STREAM_COUNT: u64 = 3;

fn stream_digest(metadata: &[u8], payload: &[u8]) -> tokio_rustls::rustls::crypto::hash::Output {
    use tokio_rustls::rustls::crypto::aws_lc_rs::cipher_suite::TLS13_AES_128_GCM_SHA256;
    let suite = TLS13_AES_128_GCM_SHA256.tls13().expect("TLS 1.3 SHA256 suite");
    let mut hash = suite.common.hash_provider.start();
    hash.update(metadata);
    hash.update(payload);
    hash.finish()
}

struct Stream {
    channel: tokio::net::UnixStream,
    previous: (u64, u64),
    profile: Profile,
    desktop: bool,
}

#[derive(Debug)]
struct StreamFailure {
    code: &'static str,
    stage: &'static str,
    direction: &'static str,
    detail: &'static str,
    sequence: Option<u64>,
    expected: usize,
    received: usize,
}

fn diagnostic_value(value: Option<impl ToString>) -> String {
    value.map_or_else(|| "-".into(), |value| value.to_string())
}

impl StreamFailure {
    fn emit(&self, profile: Profile, deadline: tokio::time::Instant) {
        eprintln!(
            "BENCH_FRAME_FAILURE={},{},{},-,{},{},{},{},{},{},{}",
            self.code, self.stage, self.direction, diagnostic_value(self.sequence),
            self.expected, self.received, profile.bytes(), diagnostic_value(monotonic_ns()),
            deadline.saturating_duration_since(tokio::time::Instant::now()).as_nanos(), self.detail,
        );
    }
}

impl Stream {
    async fn read(
        &mut self,
        buffer: &mut [u8],
        deadline: tokio::time::Instant,
        stage: &'static str,
        sequence: Option<u64>,
    ) -> Result<(), StreamFailure> {
        let expected = buffer.len();
        let mut received = 0;
        let read = async {
            while received < expected && tokio::time::Instant::now() < deadline {
                let count = self.channel.read(&mut buffer[received..]).await?;
                if count == 0 {
                    return Ok::<_, io::Error>(false);
                }
                received += count;
            }
            if received < expected {
                return Err(io::Error::from(io::ErrorKind::TimedOut));
            }
            Ok(true)
        };
        let (code, detail) = match tokio::time::timeout_at(deadline, read).await {
            Ok(Ok(true)) => return Ok(()),
            Ok(Ok(false)) if stage == "server_payload" => ("FRAME_PAYLOAD_TRUNCATED", "EOF"),
            Ok(Ok(false)) if received != 0 => ("FRAME_HEADER_TRUNCATED", "EOF"),
            Ok(Ok(false)) => ("FRAME_CHANNEL_EOF", "EOF"),
            Ok(Err(error)) if error.kind() != io::ErrorKind::TimedOut => ("FRAME_CHANNEL_IO_ERROR", io_category(&error)),
            _ => ("FRAME_READ_TIMEOUT", "TIMEOUT"),
        };
        Err(StreamFailure { code, detail, stage, direction: "READ", sequence, expected, received })
    }

    async fn request_frame(&mut self, deadline: tokio::time::Instant) -> Result<(), StreamFailure> {
        // One credit is issued only after IronRDP releases its previous update.
        let credit = async {
            if tokio::time::Instant::now() >= deadline {
                return Err(io::Error::from(io::ErrorKind::TimedOut));
            }
            self.channel.write_all(b"R").await
        };
        let failure = match tokio::time::timeout_at(deadline, credit).await {
            Ok(Ok(())) => None,
            Ok(Err(error)) if error.kind() != io::ErrorKind::TimedOut => {
                Some(("FRAME_CHANNEL_IO_ERROR", io_category(&error)))
            }
            _ => Some(("FRAME_WRITE_TIMEOUT", "TIMEOUT")),
        };
        if let Some((code, detail)) = failure {
            return Err(StreamFailure { code, detail, stage: "server_credit", direction: "WRITE",
                                       sequence: None, expected: 1, received: 0 });
        }
        Ok(())
    }

    async fn next(&mut self, mut deadline: tokio::time::Instant) -> Result<(u64, Bytes, bool, u128), StreamFailure> {
        let mut header = [0; STREAM_HEADER];
        loop {
            self.request_frame(deadline).await?;
            if !self.desktop {
                self.read(&mut header, deadline, "server_header", None).await?;
                break;
            }
            self.read(&mut header[..1], deadline, "server_header", None).await?;
            if header[0] != b'I' {
                self.read(&mut header[1..], deadline, "server_header", None).await?;
                break;
            }
            // Idle is a completed control exchange. The connection's outer
            // lifetime still applies each time this frame future stays pending.
            deadline = tokio::time::Instant::now() + Duration::from_secs(4);
        }
        let sequence = Some(u64::from_le_bytes(header[24..32].try_into().unwrap()));
        let position = stream_layout(&header, self.previous, self.profile).map_err(|error| StreamFailure {
            code: error.0, detail: error.1, stage: "server_header", direction: "READ",
            sequence, expected: STREAM_HEADER, received: STREAM_HEADER,
        })?;
        if self.desktop && self.previous.0.checked_add(1) != Some(position.0) {
            return Err(StreamFailure {
                code: "FRAME_SEQUENCE_INVALID", detail: "SEQUENCE", stage: "server_header",
                direction: "READ", sequence, expected: STREAM_HEADER, received: STREAM_HEADER,
            });
        }
        let mut pixels = Vec::new();
        let size = self.profile.bytes();
        pixels.try_reserve_exact(size).map_err(|_| StreamFailure {
            code: "FRAME_ALLOCATION_FAILED", detail: "ALLOCATION", stage: "server_payload",
            direction: "LOCAL", sequence, expected: size, received: 0,
        })?;
        pixels.resize(size, 0);
        self.read(&mut pixels, deadline, "server_payload", sequence).await?;
        let validation_start = Instant::now();
        if stream_digest(&header[..STREAM_METADATA], &pixels).as_ref() != &header[STREAM_METADATA..] {
            return Err(StreamFailure {
                code: "FRAME_DIGEST_MISMATCH", detail: "SHA256", stage: "server_payload",
                direction: "READ", sequence, expected: size, received: size,
            });
        }
        self.previous = position;
        Ok((position.0, Bytes::from(pixels), header[32] == 2, validation_start.elapsed().as_nanos()))
    }
}

#[derive(Default)]
struct ConnectionProgress {
    authentication_reached: AtomicBool,
    activated: AtomicBool,
    capture_failed: AtomicBool,
}

impl ConnectionProgress {
    fn stage(&self, frame_sent: &AtomicBool) -> &'static str {
        if frame_sent.load(Ordering::Relaxed) {
            "FIRST_FRAME_WRITTEN"
        } else if self.activated.load(Ordering::Relaxed) {
            "ACTIVATED"
        } else if self.authentication_reached.load(Ordering::Relaxed) {
            "AUTHENTICATION_DECISION_REACHED"
        } else {
            "BEFORE_AUTHENTICATION_DECISION"
        }
    }
}

struct Display {
    frame: Option<Bytes>,
    stream: Option<UnixStream>,
    frame_sent: Option<Arc<AtomicBool>>,
    profile: Profile,
    wire_bytes: Arc<AtomicU64>,
    accepted_sequence: Arc<AtomicU64>,
    desktop: bool,
    progress: Arc<ConnectionProgress>,
}

fn bitmap(data: Bytes, profile: Profile) -> DisplayUpdate {
    DisplayUpdate::Bitmap(BitmapUpdate {
        x: 0,
        y: 0,
        width: NonZeroU16::new(profile.width).expect("allowlisted width"),
        height: NonZeroU16::new(profile.height).expect("allowlisted height"),
        format: PixelFormat::BgrX32,
        data,
        stride: NonZeroUsize::new(profile.stride()).expect("allowlisted stride"),
    })
}
struct Updates {
    update: Option<DisplayUpdate>,
    frame_sent: Option<Arc<AtomicBool>>,
    stream: Option<Stream>,
    in_flight: Option<(u64, Instant, u64, u128)>,
    written: u64,
    finished: bool,
    profile: Profile,
    wire_bytes: Arc<AtomicU64>,
    accepted_sequence: Arc<AtomicU64>,
    desktop: bool,
    progress: Arc<ConnectionProgress>,
}

#[async_trait::async_trait]
impl RdpServerDisplayUpdates for Updates {
    async fn next_update(&mut self) -> ServerResult<Option<DisplayUpdate>> {
        if let Some(update) = self.update.take() {
            return Ok(Some(update));
        }
        // At the pinned revision IronRDP polls again after writing all fragments.
        let benchmark = self.profile.duration > 0;
        if let Some((sequence, started, previous_bytes, validation_ns)) = self.in_flight.take() {
            self.written += 1;
            if benchmark {
                eprintln!("BENCH_WRITTEN={sequence},{},{},{validation_ns}", started.elapsed().as_nanos(),
                          self.wire_bytes.load(Ordering::Relaxed) - previous_bytes);
            } else if self.desktop {
                if let Some(frame_sent) = self.frame_sent.take() {
                    frame_sent.store(true, Ordering::Relaxed);
                    eprintln!("DESKTOP_FIRST_FRAME=SERVER_WRITTEN");
                }
            } else {
                eprintln!("STREAM_WRITTEN_SEQUENCE={sequence}");
            }
        }
        let receiving = !self.finished && (self.desktop || benchmark || self.written < STREAM_COUNT);
        if let Some(stream) = self.stream.as_mut().filter(|_| receiving) {
            let deadline = tokio::time::Instant::now() + Duration::from_secs(if benchmark { 8 } else { 4 });
            match stream.next(deadline).await {
                Ok((sequence, data, final_frame, validation_ns)) => {
                    self.finished = final_frame;
                    self.accepted_sequence.store(sequence, Ordering::Relaxed);
                    self.in_flight = Some((sequence, Instant::now(), self.wire_bytes.load(Ordering::Relaxed), validation_ns));
                    return Ok(Some(bitmap(data, self.profile)));
                }
                Err(failure) => {
                    // EOF, malformed wire and partial reads end the connection.
                    if self.desktop {
                        eprintln!("DESKTOP_CAPTURE_FAILURE={},{},{}", failure.code, failure.stage, failure.detail);
                        // IronRDP retries Err from this callback. None terminates the
                        // display loop. Preserve the failure even if TLS shuts down.
                        self.progress.capture_failed.store(true, Ordering::Relaxed);
                        return Ok(None);
                    }
                    if benchmark {
                        failure.emit(self.profile, deadline);
                    }
                    eprintln!("STREAM_FRAME_STATUS=FAILED");
                    return Ok(None);
                }
            }
        }
        if let Some(frame_sent) = self.frame_sent.take() {
            frame_sent.store(true, Ordering::Relaxed);
            eprintln!("FRAME_SENT_STATUS=SERVER_WRITTEN");
        }
        pending().await
    }
}

#[async_trait::async_trait]
impl RdpServerDisplay for Display {
    async fn size(&mut self) -> DesktopSize {
        DesktopSize { width: self.profile.width, height: self.profile.height }
    }

    async fn offers_display_control(&mut self) -> bool {
        false
    }

    async fn updates(&mut self, _: DisplayContext) -> ServerResult<Box<dyn RdpServerDisplayUpdates>> {
        // The pinned server calls this after accepting the client's activation.
        let active = self.desktop || self.frame.is_some() || self.stream.is_some();
        if active && !self.progress.activated.swap(true, Ordering::Relaxed) {
            eprintln!("RDP_ACTIVATION_STATUS=SERVER_ACTIVE");
        }
        let stream = self.stream.take().map(tokio::net::UnixStream::from_std).transpose()
            .map_err(|error| ServerError::io("open OE-LAB frame stream", error))?
            .map(|channel| Stream { channel, previous: (0, 0), profile: self.profile, desktop: self.desktop });
        if self.desktop && stream.is_none() {
            return Err(ServerError::reason("OE-LAB", "desktop reactivation is unavailable"));
        }
        let update = self.frame.clone().map(|pixels| bitmap(pixels, self.profile));
        Ok(Box::new(Updates {
            update, stream, frame_sent: self.frame_sent.clone().filter(|_| active),
            in_flight: None, written: 0, finished: false,
            profile: self.profile, wire_bytes: self.wire_bytes.clone(),
            accepted_sequence: self.accepted_sequence.clone(),
            desktop: self.desktop, progress: self.progress.clone(),
        }))
    }
}

#[derive(Default)]
struct InputSink(u8);

impl InputSink {
    fn record(&mut self) {
        self.0 = self.0.saturating_add(1).min(16);
    }
}

impl RdpServerInputHandler for InputSink {
    fn keyboard(&mut self, _: KeyboardEvent) {
        self.record();
    }

    fn mouse(&mut self, _: MouseEvent) {
        self.record();
    }
}

struct LabSession {
    token: String,
    frame: Option<Bytes>,
    channels: Mutex<SessionChannels>,
    frame_sent: Arc<AtomicBool>,
    profile: Profile,
    wire_bytes: Arc<AtomicU64>,
    accepted_sequence: Arc<AtomicU64>,
    desktop: bool,
    credssp_domain: Option<String>,
    progress: Arc<ConnectionProgress>,
}

#[derive(Default)]
struct SessionChannels {
    frame: Option<UnixStream>,
    input: Option<UnixStream>,
}

impl LabSession {
    fn allows(&self, credentials: &Credentials) -> bool {
        let domain = credentials.domain.as_deref().unwrap_or_default();
        let valid_domain = if let Some(expected) = &self.credssp_domain {
            domain.eq_ignore_ascii_case(expected)
        } else {
            domain.is_empty() || (self.desktop && domain == ".")
        };
        self.token.len() == 48 && credentials.username == LAB_USER && valid_domain && credentials.password == self.token
    }

    fn credential_decision(&self, credentials: &Credentials, origin: Option<CredentialOrigin>) -> CredentialDecision {
        if !self.progress.authentication_reached.swap(true, Ordering::Relaxed) {
            eprintln!("AUTHENTICATION_STATUS=DECISION_REACHED");
        }
        if self.credssp_domain.is_some() && !matches!(origin, Some(CredentialOrigin::CredSspDelegated)) {
            eprintln!("LAB_IDENTITY_STATUS=CREDSSP_REQUIRED");
            return CredentialDecision::Reject;
        }
        if self.allows(credentials) {
            CredentialDecision::Accept
        } else {
            eprintln!("LAB_IDENTITY_STATUS=REJECTED");
            CredentialDecision::Reject
        }
    }
}

#[async_trait::async_trait]
impl CredentialValidator for LabSession {
    async fn validate(&self, credentials: &Credentials) -> Result<CredentialDecision, CredentialValidationError> {
        Ok(self.credential_decision(credentials, None))
    }

    async fn validate_received(
        &self, credentials: &Credentials, origin: CredentialOrigin,
    ) -> Result<CredentialDecision, CredentialValidationError> {
        Ok(self.credential_decision(credentials, Some(origin)))
    }
}

#[async_trait::async_trait]
impl ConnectionBinder for LabSession {
    async fn bind_connection(
        &self,
        credentials: &Credentials,
        desktop_size: DesktopSize,
    ) -> ServerResult<BoundConnection> {
        if !self.allows(credentials) || desktop_size.width != self.profile.width || desktop_size.height != self.profile.height {
            return Err(ServerError::reason("OE-LAB", "laboratory session refused"));
        }
        let mut channels = self.channels.lock()
            .map_err(|_| ServerError::reason("OE-LAB", "laboratory display unavailable"))?;
        if (self.frame.is_none() && channels.frame.is_none()) || (self.desktop && channels.input.is_none()) {
            return Err(ServerError::reason("OE-LAB", "laboratory frame source unavailable"));
        }
        let stream = channels.frame.take();
        let input: Box<dyn RdpServerInputHandler> = match channels.input.take() {
            Some(channel) => Box::new(DesktopInput(channel, false)),
            None => Box::new(InputSink::default()),
        };
        eprintln!("LAB_IDENTITY_STATUS=ACCEPTED");
        if self.desktop {
            eprintln!("DESKTOP_SESSION=BOUND");
        }
        Ok(BoundConnection {
            display: Box::new(Display {
                frame: self.frame.clone(), stream, frame_sent: Some(self.frame_sent.clone()),
                profile: self.profile, wire_bytes: self.wire_bytes.clone(),
                accepted_sequence: self.accepted_sequence.clone(),
                desktop: self.desktop, progress: self.progress.clone(),
            }),
            input,
        })
    }
}

// The pinned API logs and drops errors from its final TLS shutdown. Observe the
// TCP write-half shutdown, which tokio-rustls calls after flushing close_notify.
struct Transport<'a> {
    stream: tokio::net::TcpStream,
    shutdown: &'a AtomicBool,
    wire_bytes: &'a AtomicU64,
}

impl AsyncRead for Transport<'_> {
    fn poll_read(mut self: Pin<&mut Self>, cx: &mut Context<'_>, buf: &mut ReadBuf<'_>) -> Poll<io::Result<()>> {
        Pin::new(&mut self.stream).poll_read(cx, buf)
    }
}

impl AsyncWrite for Transport<'_> {
    fn poll_write(mut self: Pin<&mut Self>, cx: &mut Context<'_>, buf: &[u8]) -> Poll<io::Result<usize>> {
        let result = Pin::new(&mut self.stream).poll_write(cx, buf);
        if let Poll::Ready(Ok(bytes)) = result {
            self.wire_bytes.fetch_add(bytes as u64, Ordering::Relaxed);
        }
        result
    }

    fn poll_flush(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        Pin::new(&mut self.stream).poll_flush(cx)
    }

    fn poll_shutdown(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        let result = Pin::new(&mut self.stream).poll_shutdown(cx);
        if matches!(result, Poll::Ready(Ok(()))) {
            self.shutdown.store(true, Ordering::Relaxed);
        }
        result
    }
}

fn io_category(error: &io::Error) -> &'static str {
    match error.kind() {
        io::ErrorKind::UnexpectedEof => {
            // Pinned IronRDP framing and rustls each use a distinct internal
            // static message. Inspect it locally without printing the source.
            match error.get_ref().map(ToString::to_string).as_deref() {
                Some("not enough bytes") => "RDP_FRAMED_EOF",
                Some(message) if message.starts_with("peer closed connection without sending TLS close_notify:") => {
                    "TLS_UNCLEAN_EOF"
                }
                _ => "UNEXPECTED_EOF",
            }
        }
        io::ErrorKind::ConnectionReset => "CONNECTION_RESET",
        io::ErrorKind::BrokenPipe => "BROKEN_PIPE",
        io::ErrorKind::TimedOut => "IO_TIMEOUT",
        io::ErrorKind::InvalidData => "INVALID_TRANSPORT_DATA",
        _ => "TRANSPORT_IO",
    }
}

fn server_error_category(error: &ServerError) -> &'static str {
    match error.kind() {
        ServerErrorKind::Io(error) => io_category(error),
        ServerErrorKind::Connector(connector) => {
            if matches!(connector.kind(), ConnectorErrorKind::AccessDenied) {
                return "ACCESS_DENIED";
            }
            if connector
                .source()
                .and_then(|source| source.downcast_ref::<sspi::Error>())
                .is_some_and(|error| error.error_type == sspi::ErrorKind::LogonDenied)
            {
                return "CREDSSP_LOGON_DENIED";
            }
            // This pinned outer Display renders a static call-site context
            // and the literal "connector error". It does not format the cause.
            match error.to_string().as_str() {
                "[accept_begin failed] connector error" => "RDP_NEGOTIATION",
                "[accept_credssp] connector error" => "CREDSSP_EXCHANGE",
                "[failed to accept client during finalize] connector error" => "RDP_FINALIZATION",
                _ => "CONNECTOR",
            }
        }
        ServerErrorKind::Encode(_) => "ENCODE",
        ServerErrorKind::Decode(_) => "DECODE",
        ServerErrorKind::Pdu(_) => "PDU",
        ServerErrorKind::Reason(_) => "PROTOCOL",
        _ => "OTHER_SERVER_ERROR",
    }
}

#[derive(Debug, PartialEq, Eq)]
enum ConnectionExit {
    Complete,
    Deadline,
    Setup(&'static str),
    ServerError(&'static str),
    Premature,
    TlsShutdownIncomplete,
}

async fn connection_exit(
    connection: impl Future<Output = ServerResult<()>>,
    deadline: Duration,
    frame_sent: &AtomicBool,
    shutdown: &AtomicBool,
    progress: &ConnectionProgress,
) -> ConnectionExit {
    match tokio::time::timeout(deadline, connection).await {
        Err(_) => ConnectionExit::Deadline,
        Ok(Err(error)) => ConnectionExit::ServerError(server_error_category(&error)),
        Ok(Ok(())) if progress.capture_failed.load(Ordering::Relaxed) => ConnectionExit::ServerError("DESKTOP_CAPTURE"),
        Ok(Ok(())) if !frame_sent.load(Ordering::Relaxed) => ConnectionExit::Premature,
        Ok(Ok(())) if !shutdown.load(Ordering::Relaxed) => ConnectionExit::TlsShutdownIncomplete,
        Ok(Ok(())) => ConnectionExit::Complete,
    }
}

impl ConnectionExit {
    fn diagnostics(&self) -> (&'static str, &'static str) {
        match self {
            Self::Complete => ("SERVER_COMPLETE", "NONE"),
            Self::Setup(category) => ("NOT_STARTED", category),
            Self::Premature => ("PREMATURE", "INCOMPLETE_CONNECTION"),
            Self::TlsShutdownIncomplete => ("TLS_SHUTDOWN_INCOMPLETE", "TLS_SHUTDOWN"),
            Self::Deadline => ("DEADLINE", "CONNECTION_DEADLINE"),
            Self::ServerError(category) => ("FAILED", category),
        }
    }
}

fn inherited_local_socket(fd: RawFd, reserved: &[RawFd]) -> io::Result<UnixStream> {
    let invalid = || io::Error::new(io::ErrorKind::InvalidInput, "expected a separate private socketpair");
    if !(3..128).contains(&fd) || reserved.contains(&fd) {
        return Err(invalid());
    }
    let target = Path::new(&format!("/proc/self/fd/{fd}")).read_link()?;
    if !target.to_string_lossy().starts_with("socket:[") {
        return Err(invalid());
    }
    // SAFETY: The launcher transfers each distinct inherited descriptor once.
    let channel = UnixStream::from(unsafe { OwnedFd::from_raw_fd(fd) });
    if !channel.local_addr()?.is_unnamed() || !channel.peer_addr()?.is_unnamed() {
        return Err(invalid());
    }
    channel.set_nonblocking(true)?;
    Ok(channel)
}

fn valid_credential_domain(domain: &str) -> bool {
    let bytes = domain.as_bytes();
    (1..=15).contains(&bytes.len())
        && bytes[0].is_ascii_alphanumeric()
        && bytes.iter().all(|byte| byte.is_ascii_alphanumeric() || *byte == b'-')
}

async fn run() -> Result<ConnectionExit, Box<dyn Error>> {
    let setup_start = Instant::now();
    let mut args = std::env::args().skip(1);
    let mode = args.next();
    let display_mode = args.next();
    if mode.as_deref() != Some("--oe-lab-accepted-fd") || args.next().is_some() {
        return Err("experimental accepted loopback connection required".into());
    }
    let fd: RawFd = std::env::var("OE_RDP_FD")?.parse()?;
    if !(3..128).contains(&fd) {
        return Err("expected an inherited socket".into());
    }
    let target = Path::new(&format!("/proc/self/fd/{fd}")).read_link()?;
    if !target.to_string_lossy().starts_with("socket:[") {
        return Err("expected an inherited socket".into());
    }
    // SAFETY: The namespace launcher passes an owned socket descriptor at
    // exec, distinct from the standard streams. No other code owns it here.
    let stream = TcpStream::from(unsafe { OwnedFd::from_raw_fd(fd) });
    if stream.local_addr()? != ENDPOINT || stream.peer_addr()?.ip() != Ipv4Addr::LOCALHOST {
        return Err("expected connected private IPv4 loopback endpoints".into());
    }
    stream.set_nonblocking(true)?;

    let direct = display_mode.as_deref() == Some("--desktop-direct");
    let desktop = direct || display_mode.as_deref() == Some("--desktop");
    let setup_failure = |category| {
        if desktop {
            eprintln!("DESKTOP_PROTOCOL_SETUP={category},{}", setup_start.elapsed().as_millis());
        }
        Ok(ConnectionExit::Setup(category))
    };
    let mut token = String::new();
    if File::open("token").and_then(|file| file.take(49).read_to_string(&mut token)).is_err()
        || token.len() != 48
        || !token.bytes().all(|byte| byte.is_ascii_hexdigit())
    {
        return setup_failure("AUTHENTICATION_CONFIGURATION");
    }
    let size = std::env::var("OE_RESOLUTION").unwrap_or_else(|_| "320x240".into());
    let duration = std::env::var("OE_BENCH_DURATION").unwrap_or_else(|_| "0".into()).parse()?;
    let credssp_domain = if direct {
        std::panic::set_hook(Box::new(|_| eprintln!("DESKTOP_PROTOCOL_FAILURE=PANIC")));
        let Ok(domain) = std::env::var("OE_LAB_CREDENTIAL_DOMAIN") else {
            return setup_failure("AUTHENTICATION_CONFIGURATION");
        };
        if !valid_credential_domain(&domain) {
            return setup_failure("AUTHENTICATION_CONFIGURATION");
        }
        Some(domain)
    } else {
        None
    };
    let profile = if desktop { Profile::parse_desktop(&size, duration)? } else { Profile::parse(&size, duration)? };
    if (duration > 0 && display_mode.as_deref() != Some("--wayland-stream"))
        || (!desktop && display_mode.as_deref() != Some("--wayland-stream")
            && display_mode.as_deref() != Some("--auth-only") && size != "320x240")
    {
        return Err("unsupported display profile".into());
    }
    let frame_sent = Arc::new(AtomicBool::new(false));
    let progress = Arc::new(ConnectionProgress::default());
    let wire_bytes = Arc::new(AtomicU64::new(0));
    let accepted_sequence = Arc::new(AtomicU64::new(0));
    let mut channels = SessionChannels::default();
    let mut desktop_ready = None;
    let frame = match display_mode.as_deref() {
        None => Some(load_frame("frame.bin")?),
        Some("--wayland-frame") => Some(load_frame("/app/capture.bin")?),
        Some("--auth-only") => None,
        Some("--wayland-stream" | "--desktop" | "--desktop-direct") => {
            let channel_fd: RawFd = std::env::var("OE_STREAM_FD")?.parse()?;
            channels.frame = Some(inherited_local_socket(channel_fd, &[fd])?);
            if desktop {
                let input_fd: RawFd = std::env::var("OE_INPUT_FD")?.parse()?;
                channels.input = Some(inherited_local_socket(input_fd, &[fd, channel_fd])?);
                let ready_fd: RawFd = std::env::var("OE_DESKTOP_READY_FD")?.parse()?;
                desktop_ready = Some(inherited_local_socket(ready_fd, &[fd, channel_fd, input_fd])?);
            }
            None
        }
        _ => return Err("unsupported frame provider".into()),
    };
    let session = Arc::new(LabSession {
        token, frame, frame_sent: frame_sent.clone(), channels: Mutex::new(channels),
        profile, wire_bytes: wire_bytes.clone(), accepted_sequence: accepted_sequence.clone(),
        desktop, credssp_domain, progress: progress.clone(),
    });
    let Ok(tls) = TlsIdentityCtx::init_from_paths(Path::new("server.pem"), Path::new("server.key.pem")) else {
        return setup_failure("TLS_IDENTITY");
    };
    if aws_lc_rs::default_provider().install_default().is_err() {
        return setup_failure("TLS_CONFIGURATION");
    }
    // Keep rustls' default disabled key logging. The upstream example helper
    // opts into SSLKEYLOGFILE when making its acceptor.
    let Ok(config) = ServerConfig::builder().with_no_client_auth().with_single_cert(tls.certs, tls.priv_key) else {
        return setup_failure("TLS_CONFIGURATION");
    };
    let acceptor = TlsAcceptor::from(Arc::new(config));
    let builder = RdpServer::builder().with_addr(ENDPOINT);
    let builder = if direct { builder.with_hybrid(acceptor, tls.pub_key) } else { builder.with_tls(acceptor) };
    let credssp_identity = session.credssp_domain.as_ref().map(|domain| Credentials {
        username: LAB_USER.to_owned(), password: session.token.clone(), domain: Some(domain.clone()),
    });
    let mut server = builder
        .with_no_input()
        .with_display_handler(Display { frame: None, stream: None, frame_sent: None,
                                        profile, wire_bytes: wire_bytes.clone(),
                                        accepted_sequence: accepted_sequence.clone(), desktop: false,
                                        progress: progress.clone() })
        .with_max_request_size(1024 * 1024)
        .with_credential_validator(Some(session.clone()))
        .with_connection_binder(Some(session))
        .build();
    if direct {
        // The Rust CredSSP acceptor needs a preloaded identity for its proof exchange.
        // The validator checks the delegated credentials before binding graphics/input.
        server.set_credentials(credssp_identity);
    }
    let shutdown = AtomicBool::new(false);
    let stream = Transport {
        stream: tokio::net::TcpStream::from_std(stream)?, shutdown: &shutdown, wire_bytes: &wire_bytes,
    };
    let deadline = if desktop { Duration::from_secs(150) }
                   else if profile.duration > 0 { Duration::from_secs(profile.duration + 18) }
                   else { CONNECTION_TIMEOUT };
    if let Some(mut ready) = desktop_ready {
        ready.write_all(b"P")?;
    }
    let start = Instant::now();
    let result = connection_exit(server.run_connection(stream), deadline, &frame_sent, &shutdown, &progress).await;
    if desktop {
        let (_, category) = result.diagnostics();
        let outcome = match result {
            ConnectionExit::Complete => "NORMAL_SHUTDOWN",
            ConnectionExit::Deadline => "TIMEOUT",
            _ if !frame_sent.load(Ordering::Relaxed) => "INCOMPLETE",
            _ => "TERMINATED",
        };
        eprintln!("DESKTOP_PROTOCOL_EXIT={outcome},{},{category},{}", progress.stage(&frame_sent),
                  start.elapsed().as_millis());
    }
    if profile.duration > 0 {
        let failure = match result {
            ConnectionExit::Complete => None,
            ConnectionExit::Setup(category) => Some(("FRAME_RDP_CONNECTION_FAILED", category)),
            ConnectionExit::Deadline => Some(("FRAME_DEADLINE_EXPIRED", "CONNECTION_DEADLINE")),
            ConnectionExit::ServerError(category) => Some(("FRAME_RDP_CONNECTION_FAILED", category)),
            ConnectionExit::Premature => Some(("FRAME_RDP_CONNECTION_FAILED", "INCOMPLETE_CONNECTION")),
            ConnectionExit::TlsShutdownIncomplete => Some(("FRAME_RDP_CONNECTION_FAILED", "TLS_SHUTDOWN")),
        };
        if let Some((code, detail)) = failure {
            let sequence = accepted_sequence.load(Ordering::Relaxed);
            eprintln!("BENCH_FRAME_FAILURE={code},server_connection,LOCAL,-,{},-,-,{},{},{},{detail}",
                      diagnostic_value((sequence != 0).then_some(sequence)), profile.bytes(),
                      diagnostic_value(monotonic_ns()), deadline.saturating_sub(start.elapsed()).as_nanos());
        }
        eprintln!("BENCH_TCP_TX={},{}", wire_bytes.load(Ordering::Relaxed), start.elapsed().as_nanos());
    }
    Ok(result)
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> ExitCode {
    let (disconnect, error) = run().await.map_or(("NOT_STARTED", "SETUP"), |result| result.diagnostics());
    eprintln!("DISCONNECT_STATUS={disconnect}");
    eprintln!("SERVER_ERROR_CATEGORY={error}");
    if error == "NONE" { ExitCode::SUCCESS } else { ExitCode::FAILURE }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::future::ready;

    #[test]
    fn decodes_exactly_one_fixed_frame_without_changing_pixels() -> io::Result<()> {
        let mut wire = b"OER1".to_vec();
        wire.extend_from_slice(&WIDTH.to_le_bytes());
        wire.extend_from_slice(&HEIGHT.to_le_bytes());
        wire.extend_from_slice(&(STRIDE as u32).to_le_bytes());
        wire.extend_from_slice(&FRAME_SEQUENCE.to_le_bytes());
        wire.resize(HEADER_SIZE + FRAME_SIZE, 0);
        wire[HEADER_SIZE..HEADER_SIZE + 4].copy_from_slice(&[1, 2, 3, 0]);
        assert_eq!(&decode_frame(wire.clone())?[..], &wire[HEADER_SIZE..]);
        for index in [0, 4, 6, 8, 12] {
            let mut invalid = wire.clone();
            invalid[index] ^= 1;
            assert!(decode_frame(invalid).is_err());
        }
        wire.pop();
        assert!(decode_frame(wire).is_err());
        Ok(())
    }

    #[tokio::test(flavor = "current_thread")]
    async fn stream_rejects_truncation_and_digest_mismatch() -> io::Result<()> {
        let mut header = [0; STREAM_HEADER];
        header[..4].copy_from_slice(b"OES1");
        for (offset, value) in [(4, u32::from(WIDTH)), (8, u32::from(HEIGHT)), (12, 1),
                                (16, STRIDE as u32), (20, FRAME_SIZE as u32)] {
            header[offset..offset + 4].copy_from_slice(&value.to_le_bytes());
        }
        for (offset, value) in [(24, 2_u64), (32, 1), (40, 3), (48, 2)] {
            header[offset..offset + 8].copy_from_slice(&value.to_le_bytes());
        }
        assert_eq!(stream_layout(&header, (1, 2), Profile::DEFAULT)?, (2, 3));
        assert!(stream_layout(&header, (2, 2), Profile::DEFAULT).is_err());
        let mut oversized = header;
        oversized[20..24].copy_from_slice(&u32::MAX.to_le_bytes());
        assert!(stream_layout(&oversized, (1, 2), Profile::DEFAULT).is_err());

        let pixels = vec![0; FRAME_SIZE];
        let digest = stream_digest(&header[..STREAM_METADATA], &pixels);
        header[STREAM_METADATA..].copy_from_slice(digest.as_ref());
        for (len, corrupt) in [(FRAME_SIZE, false), (FRAME_SIZE, true), (FRAME_SIZE - 1, false)] {
            let (mut producer, consumer) = tokio::net::UnixStream::pair()?;
            let mut stream = Stream { channel: consumer, previous: (1, 2), profile: Profile::DEFAULT, desktop: false };
            let mut wire_header = header;
            wire_header[STREAM_METADATA] ^= u8::from(corrupt);
            let send = async {
                assert_eq!(producer.read_u8().await?, b'R');
                producer.write_all(&wire_header).await?;
                producer.write_all(&pixels[..len]).await?;
                producer.shutdown().await
            };
            let deadline = tokio::time::Instant::now() + Duration::from_secs(2);
            let (received, sent) = tokio::time::timeout(Duration::from_secs(3), async {
                tokio::join!(stream.next(deadline), send)
            }).await.map_err(io::Error::other)?;
            sent?;
            match (len, corrupt) {
                (_, true) => assert_eq!(received.unwrap_err().code, "FRAME_DIGEST_MISMATCH"),
                (FRAME_SIZE, false) => assert_eq!(received.unwrap().0, 2),
                _ => {
                    let error = received.unwrap_err();
                    assert_eq!(error.code, "FRAME_PAYLOAD_TRUNCATED");
                    assert_eq!((error.expected, error.received), (FRAME_SIZE, FRAME_SIZE - 1));
                }
            }
        }
        Ok(())
    }

    #[tokio::test(flavor = "current_thread")]
    async fn desktop_idle_keeps_credit_protocol_and_rejects_sequence_gap() -> io::Result<()> {
        let (mut producer, consumer) = tokio::net::UnixStream::pair()?;
        let profile = Profile::DEFAULT;
        let mut stream = Stream { channel: consumer, previous: (0, 0), profile, desktop: true };
        let mut header = [0; STREAM_HEADER];
        header[..4].copy_from_slice(b"OES1");
        for (offset, value) in [(4, u32::from(WIDTH)), (8, u32::from(HEIGHT)), (12, 1),
                                (16, STRIDE as u32), (20, FRAME_SIZE as u32)] {
            header[offset..offset + 4].copy_from_slice(&value.to_le_bytes());
        }
        for (offset, value) in [(24, 2_u64), (32, 1), (40, 3), (48, 2)] {
            header[offset..offset + 8].copy_from_slice(&value.to_le_bytes());
        }
        let send = async {
            assert_eq!(producer.read_u8().await?, b'R');
            producer.write_all(b"I").await?;
            assert_eq!(producer.read_u8().await?, b'R');
            producer.write_all(&header).await
        };
        let deadline = tokio::time::Instant::now() + Duration::from_secs(2);
        let (received, sent) = tokio::time::timeout(Duration::from_secs(3), async {
            tokio::join!(stream.next(deadline), send)
        }).await.map_err(io::Error::other)?;
        sent?;
        assert_eq!(received.unwrap_err().code, "FRAME_SEQUENCE_INVALID");
        assert_eq!(stream.previous, (0, 0));
        Ok(())
    }

    #[test]
    fn only_synthetic_identity_is_allowed() {
        let mut session = LabSession {
            token: "a".repeat(48),
            frame: Some(Bytes::new()),
            channels: Mutex::new(SessionChannels::default()),
            frame_sent: Arc::default(),
            profile: Profile::DEFAULT,
            wire_bytes: Arc::default(),
            accepted_sequence: Arc::default(),
            desktop: false,
            credssp_domain: None,
            progress: Arc::default(),
        };
        let mut credentials = Credentials {
            username: "oe-lab".into(),
            password: session.token.clone(),
            domain: None,
        };
        assert!(session.allows(&credentials));
        credentials.domain = Some(".".into());
        assert!(!session.allows(&credentials));
        session.desktop = true;
        assert!(session.allows(&credentials));
        credentials.domain = Some("enterprise".into());
        assert!(!session.allows(&credentials));
        credentials.domain = None;
        credentials.username = "another-user".into();
        assert!(!session.allows(&credentials));
        credentials.username = "oe-lab".into();
        const DOMAIN: &str = "WIN-LAB";
        assert!(valid_credential_domain(DOMAIN));
        for invalid in ["", "-LAB", "LAB.EXAMPLE", "WORKGROUP/USER", "ABCDEFGHIJKLMNOP"] {
            assert!(!valid_credential_domain(invalid));
        }
        session.credssp_domain = Some(DOMAIN.into());
        assert!(!session.allows(&credentials));
        credentials.domain = Some(DOMAIN.into());
        assert!(matches!(session.credential_decision(&credentials, None), CredentialDecision::Reject));
        assert!(matches!(
            session.credential_decision(&credentials, Some(CredentialOrigin::ClientInfo)), CredentialDecision::Reject
        ));
        assert!(matches!(
            session.credential_decision(&credentials, Some(CredentialOrigin::CredSspDelegated)), CredentialDecision::Accept
        ));
        credentials.password.clear();
        assert!(!session.allows(&credentials));
        assert!(matches!(
            session.credential_decision(&credentials, Some(CredentialOrigin::CredSspDelegated)), CredentialDecision::Reject
        ));
        session.token.clear();
        assert!(!session.allows(&credentials));
    }

    #[tokio::test(flavor = "current_thread")]
    async fn hybrid_negotiation_requires_credssp_on_the_wire() -> io::Result<()> {
        use tokio_rustls::rustls::{ServerConfig, crypto::aws_lc_rs, server::ResolvesServerCertUsingSni};

        for (offered, selected) in [(1, None), (3, Some(2)), (11, Some(8))] {
            // Stop after X.224 selection. No network socket, credentials or certificate is needed.
            let tls = ServerConfig::builder_with_provider(Arc::new(aws_lc_rs::default_provider()))
                .with_safe_default_protocol_versions().map_err(io::Error::other)?
                .with_no_client_auth()
                .with_cert_resolver(Arc::new(ResolvesServerCertUsingSni::new()));
            let mut server = RdpServer::builder()
                .with_addr(ENDPOINT)
                .with_hybrid(tokio_rustls::TlsAcceptor::from(Arc::new(tls)), Vec::new())
                .with_no_input()
                .with_no_display()
                .build();
            let (mut client, stream) = tokio::io::duplex(128);
            let negotiate = async {
                client.write_all(&[3, 0, 0, 19, 14, 0xe0, 0, 0, 0, 0, 0, 1, 0, 8, 0, offered, 0, 0, 0]).await?;
                let mut reply = [0; 19];
                let count = client.read(&mut reply).await?;
                if count > 0 {
                    client.read_exact(&mut reply[count..]).await?;
                }
                client.shutdown().await?;
                Ok::<_, io::Error>((count, reply))
            };
            let (result, wire) = tokio::time::timeout(Duration::from_secs(2), async {
                tokio::join!(server.run_connection(stream), negotiate)
            }).await.map_err(io::Error::other)?;
            let (count, reply) = wire?;
            if let Some(protocol) = selected {
                assert!(result.is_ok(), "the pinned managed TLS path absorbs an early TLS EOF");
                assert!(count > 0);
                assert_eq!(&reply[11..], &[2, reply[12], 8, 0, protocol, 0, 0, 0]);
            } else {
                assert_eq!(server_error_category(&result.expect_err("TLS-only offer must fail")), "RDP_NEGOTIATION");
                if count > 0 {
                    assert_eq!(&reply[11..], &[3, 0, 8, 0, 5, 0, 0, 0]);
                }
            }
        }
        Ok(())
    }

    #[test]
    fn connector_diagnostics_report_only_known_categories() {
        use ironrdp_acceptor::{ConnectorError, ConnectorErrorExt as _};

        for (context, category) in [
            ("accept_credssp", "CREDSSP_EXCHANGE"),
            ("failed to accept client during finalize", "RDP_FINALIZATION"),
            ("unknown call site", "CONNECTOR"),
        ] {
            let error = ServerError::new(context, ServerErrorKind::Connector(ConnectorError::general("fixture detail")));
            assert_eq!(server_error_category(&error), category);
        }
        let logon_denied = sspi::Error::new(sspi::ErrorKind::LogonDenied, "fixture detail");
        let connector = ConnectorError::custom("Credssp server error", logon_denied);
        let error = ServerError::new("accept_credssp", ServerErrorKind::Connector(connector));
        assert_eq!(server_error_category(&error), "CREDSSP_LOGON_DENIED");
    }

    #[test]
    fn input_sink_saturates() {
        let mut sink = InputSink::default();
        for _ in 0..32 {
            sink.keyboard(KeyboardEvent::Pressed { code: 1, extended: false });
        }
        assert_eq!(sink.0, 16);
    }

    #[tokio::test(flavor = "current_thread")]
    async fn requires_frame_write_and_tls_shutdown_for_normal_disconnect() {
        let frame_sent = AtomicBool::new(false);
        let shutdown = AtomicBool::new(false);
        let progress = ConnectionProgress::default();
        assert_eq!(progress.stage(&frame_sent), "BEFORE_AUTHENTICATION_DECISION");
        assert_eq!(
            connection_exit(ready(Ok(())), CONNECTION_TIMEOUT, &frame_sent, &shutdown, &progress).await,
            ConnectionExit::Premature
        );
        progress.authentication_reached.store(true, Ordering::Relaxed);
        assert_eq!(progress.stage(&frame_sent), "AUTHENTICATION_DECISION_REACHED");
        progress.activated.store(true, Ordering::Relaxed);
        assert_eq!(progress.stage(&frame_sent), "ACTIVATED");
        frame_sent.store(true, Ordering::Relaxed);
        assert_eq!(
            connection_exit(ready(Ok(())), CONNECTION_TIMEOUT, &frame_sent, &shutdown, &progress).await,
            ConnectionExit::TlsShutdownIncomplete
        );
        shutdown.store(true, Ordering::Relaxed);
        assert_eq!(
            connection_exit(ready(Ok(())), CONNECTION_TIMEOUT, &frame_sent, &shutdown, &progress).await,
            ConnectionExit::Complete
        );
    }

    #[tokio::test(flavor = "current_thread")]
    async fn desktop_capture_eof_stops_updates_and_cannot_report_normal_shutdown() -> io::Result<()> {
        let (consumer, producer) = UnixStream::pair()?;
        consumer.set_nonblocking(true)?;
        producer.shutdown(std::net::Shutdown::Write)?;
        let progress = Arc::new(ConnectionProgress::default());
        let profile = Profile::parse_desktop("1280x720", 0)?;
        let stream = Stream {
            channel: tokio::net::UnixStream::from_std(consumer)?,
            previous: (0, 0), profile, desktop: true,
        };
        let mut updates = Updates {
            update: None, stream: Some(stream), frame_sent: None, in_flight: None,
            written: 1, finished: false, profile, wire_bytes: Arc::default(),
            accepted_sequence: Arc::default(), desktop: true, progress: progress.clone(),
        };
        let result = tokio::time::timeout(Duration::from_secs(2), updates.next_update()).await
            .map_err(io::Error::other)?;
        assert!(matches!(result, Ok(None)));
        let frame_sent = AtomicBool::new(true);
        let shutdown = AtomicBool::new(true);
        let exit = connection_exit(ready(Ok(())), CONNECTION_TIMEOUT, &frame_sent, &shutdown, &progress).await;
        assert_eq!(exit.diagnostics(), ("FAILED", "DESKTOP_CAPTURE"));
        Ok(())
    }

    #[tokio::test(flavor = "current_thread")]
    async fn propagates_transport_failure_even_after_the_frame() {
        let frame_sent = AtomicBool::new(true);
        let shutdown = AtomicBool::new(false);
        let progress = ConnectionProgress::default();
        for (kind, category) in [
            (io::ErrorKind::UnexpectedEof, "UNEXPECTED_EOF"),
            (io::ErrorKind::ConnectionReset, "CONNECTION_RESET"),
            (io::ErrorKind::BrokenPipe, "BROKEN_PIPE"),
        ] {
            let error = ServerError::io("read pdu", io::Error::from(kind));
            assert_eq!(
                connection_exit(ready(Err(error)), CONNECTION_TIMEOUT, &frame_sent, &shutdown, &progress).await,
                ConnectionExit::ServerError(category)
            );
        }
    }

    #[test]
    fn distinguishes_framed_eof_from_tls_truncation() {
        let framed = io::Error::new(io::ErrorKind::UnexpectedEof, "not enough bytes");
        let truncated = io::Error::new(
            io::ErrorKind::UnexpectedEof,
            "peer closed connection without sending TLS close_notify: details",
        );
        assert_eq!(io_category(&framed), "RDP_FRAMED_EOF");
        assert_eq!(io_category(&truncated), "TLS_UNCLEAN_EOF");
    }

    #[tokio::test(flavor = "current_thread")]
    async fn stalled_disconnect_hits_deadline() {
        let frame_sent = AtomicBool::new(true);
        let shutdown = AtomicBool::new(false);
        let progress = ConnectionProgress::default();
        assert_eq!(
            connection_exit(pending(), Duration::from_millis(1), &frame_sent, &shutdown, &progress).await,
            ConnectionExit::Deadline
        );
    }
}
