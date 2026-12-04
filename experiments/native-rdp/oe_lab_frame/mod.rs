// SPDX-License-Identifier: MIT
//! Fixed resolution and allocation checks for persistent OE-LAB envelopes.

use std::{ffi::c_long, io};

pub(crate) const STREAM_METADATA: usize = 64;
pub(crate) const STREAM_HEADER: usize = STREAM_METADATA + 32;

pub(crate) fn monotonic_ns() -> Option<u64> {
    #[repr(C)]
    struct Timespec {
        seconds: c_long,
        nanoseconds: c_long,
    }
    unsafe extern "C" {
        fn clock_gettime(clock: std::ffi::c_int, time: *mut Timespec) -> std::ffi::c_int;
    }
    const CLOCK_MONOTONIC: std::ffi::c_int = 1;
    let mut time = Timespec { seconds: 0, nanoseconds: 0 };
    // SAFETY: Linux CLOCK_MONOTONIC writes a timespec to the supplied pointer.
    if unsafe { clock_gettime(CLOCK_MONOTONIC, &mut time) } != 0 {
        return None;
    }
    u64::try_from(time.seconds).ok()?.checked_mul(1_000_000_000)?
        .checked_add(u64::try_from(time.nanoseconds).ok()?)
}

#[derive(Clone, Copy)]
pub(crate) struct Profile {
    pub(crate) width: u16,
    pub(crate) height: u16,
    pub(crate) duration: u64,
}

impl Profile {
    pub(crate) const DEFAULT: Self = Self { width: 320, height: 240, duration: 0 };

    pub(crate) fn parse(size: &str, duration: u64) -> io::Result<Self> {
        let (width, height) = match size {
            "320x240" => (320, 240),
            "640x480" => (640, 480),
            "1280x720" => (1280, 720),
            "1920x1080" => (1920, 1080),
            "2560x1440" => (2560, 1440),
            "3840x2160" => (3840, 2160),
            _ => return Err(io::Error::new(io::ErrorKind::InvalidInput, "unsupported desktop size")),
        };
        if !matches!(duration, 0 | 10 | 30 | 120) {
            return Err(io::Error::new(io::ErrorKind::InvalidInput, "unsupported benchmark duration"));
        }
        Ok(Self { width, height, duration })
    }

    pub(crate) fn parse_desktop(size: &str, duration: u64) -> io::Result<Self> {
        match (size, duration) {
            ("1024x768", 0) => Ok(Self { width: 1024, height: 768, duration }),
            ("1280x720", 0) => Self::parse(size, duration),
            _ => Err(io::Error::new(io::ErrorKind::InvalidInput, "unsupported desktop size or duration")),
        }
    }

    pub(crate) fn stride(self) -> usize {
        usize::from(self.width) * 4
    }

    pub(crate) fn bytes(self) -> usize {
        self.stride() * usize::from(self.height)
    }
}

#[derive(Debug)]
pub(crate) struct HeaderFailure(pub(crate) &'static str, pub(crate) &'static str);

impl From<HeaderFailure> for io::Error {
    fn from(error: HeaderFailure) -> Self {
        io::Error::new(io::ErrorKind::InvalidData, error.0)
    }
}

pub(crate) fn stream_layout(
    header: &[u8; STREAM_HEADER],
    previous: (u64, u64),
    profile: Profile,
) -> Result<(u64, u64), HeaderFailure> {
    let u32_at = |index| u32::from_le_bytes(header[index..index + 4].try_into().unwrap());
    let u64_at = |index| u64::from_le_bytes(header[index..index + 8].try_into().unwrap());
    let (width, height, format, stride, size) = (u32_at(4), u32_at(8), u32_at(12), u32_at(16), u32_at(20));
    let (sequence, generation, capture, start, conversion) =
        (u64_at(24), u64_at(32), u64_at(40), u64_at(48), u64_at(56));
    let benchmark = profile.duration > 0;
    if &header[..4] != (if benchmark { b"OES2" } else { b"OES1" }) {
        return Err(HeaderFailure("FRAME_HEADER_INVALID", "MAGIC"));
    }
    if format != 1 {
        return Err(HeaderFailure("FRAME_HEADER_INVALID", "FORMAT"));
    }
    if width != u32::from(profile.width) || height != u32::from(profile.height) {
        return Err(HeaderFailure("FRAME_GEOMETRY_INVALID", "DIMENSIONS"));
    }
    if width.checked_mul(4) != Some(stride) {
        return Err(HeaderFailure("FRAME_GEOMETRY_INVALID", "STRIDE"));
    }
    if stride.checked_mul(height) != Some(size) || size as usize != profile.bytes() {
        return Err(HeaderFailure("FRAME_LENGTH_INVALID", "LENGTH"));
    }
    if generation != 1 && !(benchmark && generation == 2) {
        return Err(HeaderFailure("FRAME_SEQUENCE_INVALID", "GENERATION"));
    }
    if sequence <= previous.0 || (benchmark && sequence > profile.duration * 240 + 1) {
        return Err(HeaderFailure("FRAME_SEQUENCE_INVALID", "SEQUENCE"));
    }
    if capture <= previous.1 || start == 0 || start > capture || conversion > 2_000_000_000 {
        return Err(HeaderFailure("FRAME_TIMESTAMP_INVALID", "TIMESTAMP"));
    }
    Ok((sequence, capture))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn header(profile: Profile) -> [u8; STREAM_HEADER] {
        let mut header = [0; STREAM_HEADER];
        header[..4].copy_from_slice(b"OES2");
        for (index, value) in [
            (4, u32::from(profile.width)), (8, u32::from(profile.height)), (12, 1),
            (16, profile.stride() as u32), (20, profile.bytes() as u32),
        ] {
            header[index..index + 4].copy_from_slice(&value.to_le_bytes());
        }
        for (index, value) in [(24, 2u64), (32, 2), (40, 100), (48, 90), (56, 1)] {
            header[index..index + 8].copy_from_slice(&value.to_le_bytes());
        }
        header
    }

    #[test]
    fn supported_resolutions_use_exact_sizes() -> io::Result<()> {
        assert_eq!(Profile::DEFAULT.bytes(), 307_200);
        for (name, bytes) in [
            ("320x240", 307_200), ("640x480", 1_228_800), ("1280x720", 3_686_400),
            ("1920x1080", 8_294_400), ("2560x1440", 14_745_600), ("3840x2160", 33_177_600),
        ] {
            let profile = Profile::parse(name, 10)?;
            assert_eq!(profile.bytes(), bytes);
            assert_eq!(stream_layout(&header(profile), (1, 50), profile)?, (2, 100));
            assert!(stream_layout(&header(profile), (1, 50), Profile::DEFAULT).is_err());
        }
        assert!(Profile::parse("3840x2161", 10).is_err());
        assert!(Profile::parse("3840x2160", 12).is_err());
        Ok(())
    }

    #[test]
    fn validates_before_allocating() -> io::Result<()> {
        let before = monotonic_ns().unwrap();
        assert!(monotonic_ns().unwrap() >= before);
        let profile = Profile::parse("3840x2160", 120)?;
        for (index, detail) in [(0, "MAGIC"), (4, "DIMENSIONS"), (8, "DIMENSIONS"),
                                (12, "FORMAT"), (16, "STRIDE"), (20, "LENGTH"),
                                (32, "GENERATION"), (48, "TIMESTAMP")] {
            let mut wire = header(profile);
            wire[index..index + 4].copy_from_slice(&u32::MAX.to_le_bytes());
            assert_eq!(stream_layout(&wire, (1, 50), profile).unwrap_err().1, detail);
        }
        let mut wire = header(profile);
        wire[24..32].copy_from_slice(&(240 * profile.duration + 2).to_le_bytes());
        assert!(stream_layout(&wire, (1, 50), profile).is_err());
        assert!(stream_layout(&header(profile), (2, 50), profile).is_err());
        assert!(stream_layout(&header(profile), (1, 100), profile).is_err());
        Ok(())
    }

    #[test]
    fn desktop_rejects_geometry_changes_and_benchmark_only_sizes() -> io::Result<()> {
        let small = Profile::parse_desktop("1024x768", 0)?;
        let baseline = Profile::parse_desktop("1280x720", 0)?;
        assert_eq!((small.stride(), small.bytes()), (4096, 3_145_728));
        assert_eq!((baseline.stride(), baseline.bytes()), (5120, 3_686_400));
        let mut wire = header(small);
        wire[..4].copy_from_slice(b"OES1");
        wire[32..40].copy_from_slice(&1u64.to_le_bytes());
        assert_eq!(stream_layout(&wire, (1, 50), small)?, (2, 100));
        assert_eq!(stream_layout(&wire, (1, 50), baseline).unwrap_err().1, "DIMENSIONS");
        assert!(Profile::parse("1024x768", 10).is_err());
        assert!(Profile::parse_desktop("1024x768", 10).is_err());
        for size in ["1600x900", "1920x1080", "2560x1440", "3840x2160"] {
            assert!(Profile::parse_desktop(size, 0).is_err());
        }
        Ok(())
    }
}
