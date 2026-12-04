// SPDX-License-Identifier: MIT
//! Input on a session-owned inherited descriptor. No desktop discovery.

use std::{io::Write as _, net::Shutdown, os::unix::net::UnixStream};

use ironrdp_server::{KeyboardEvent, MouseButton, MouseEvent, RdpServerInputHandler};

pub(crate) struct DesktopInput(pub(crate) UnixStream, pub(crate) bool);

fn record(kind: u8, first: i32, second: i32) -> [u8; 9] {
    let mut data = [kind; 9];
    data[1..5].copy_from_slice(&first.to_le_bytes());
    data[5..9].copy_from_slice(&second.to_le_bytes());
    data
}

impl DesktopInput {
    fn send(&mut self, kind: u8, first: i32, second: i32) {
        if !self.1 && self.0.write_all(&record(kind, first, second)).is_err() {
            self.1 = true;
            self.close();
            eprintln!("DESKTOP_INPUT_STATUS=CHANNEL_FAILED");
        }
    }

    fn close(&self) {
        let _ = self.0.shutdown(Shutdown::Write);
    }

    fn button(&mut self, motion: (u8, i32, i32), button: MouseButton, pressed: bool) {
        let index = match button {
            MouseButton::Left => 0,
            MouseButton::Right => 1,
            MouseButton::Middle => 2,
            MouseButton::X1 => 3,
            MouseButton::X2 => 4,
            _ => return,
        };
        self.send(motion.0, motion.1, motion.2);
        self.send(b'B', index, i32::from(pressed));
    }
}

impl Drop for DesktopInput {
    fn drop(&mut self) {
        self.close();
    }
}

impl RdpServerInputHandler for DesktopInput {
    fn keyboard(&mut self, event: KeyboardEvent) {
        match event {
            KeyboardEvent::Pressed { code, extended } => {
                self.send(b'K', i32::from(code), 1 | (i32::from(extended) << 1))
            }
            KeyboardEvent::Released { code, extended } => {
                self.send(b'K', i32::from(code), i32::from(extended) << 1)
            }
            KeyboardEvent::Synchronize(flags) => self.send(b'L', i32::from(flags.bits()) & 7, 0),
            KeyboardEvent::UnicodePressed(_) | KeyboardEvent::UnicodeReleased(_) => {}
        }
    }

    fn mouse(&mut self, event: MouseEvent) {
        match event {
            MouseEvent::Move { x, y } => self.send(b'M', x.into(), y.into()),
            MouseEvent::RelMove { x, y } => self.send(b'R', x, y),
            MouseEvent::Button { x, y, button, pressed } => {
                self.button((b'M', x.into(), y.into()), button, pressed);
            }
            MouseEvent::ButtonRel { x, y, button, pressed } => {
                self.button((b'R', x, y), button, pressed);
            }
            MouseEvent::VerticalScroll { value } => self.send(b'S', 0, value.into()),
            MouseEvent::HorizontalScroll { value } => self.send(b'S', value.into(), 0),
            MouseEvent::Scroll { x, y } => self.send(b'S', x, y),
            _ => {}
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{io::{self, Read as _}, time::Duration};

    #[test]
    fn desktop_input_record_has_signed_little_endian_fields() {
        assert_eq!(record(b'R', -128, 256), [b'R', 128, 255, 255, 255, 0, 1, 0, 0]);
    }

    #[test]
    fn button_coordinates_precede_button_and_drop_shuts_down() -> io::Result<()> {
        let (sender, mut receiver) = UnixStream::pair()?;
        receiver.set_read_timeout(Some(Duration::from_secs(2)))?;
        let mut input = DesktopInput(sender, false);
        input.mouse(MouseEvent::Button { x: 200, y: 120, button: MouseButton::Left, pressed: true });
        input.mouse(MouseEvent::ButtonRel { x: -1, y: 2, button: MouseButton::Left, pressed: false });
        input.keyboard(KeyboardEvent::Pressed { code: 29, extended: true });
        input.keyboard(KeyboardEvent::Released { code: 29, extended: true });
        drop(input);
        let mut events = Vec::new();
        receiver.read_to_end(&mut events)?;
        assert_eq!(events, [
            record(b'M', 200, 120), record(b'B', 0, 1),
            record(b'R', -1, 2), record(b'B', 0, 0),
            record(b'K', 29, 3), record(b'K', 29, 2),
        ].concat());
        Ok(())
    }
}
