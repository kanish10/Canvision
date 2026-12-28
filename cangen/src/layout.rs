//! Where a signal's bits sit in the payload.
//!
//! There are two views on purpose. [`segments`] computes byte-sized pieces with
//! arithmetic and is what the code generator uses. [`bit_positions`] walks one
//! bit at a time, straight from the DBC rules, and is what the reference codec
//! uses. A mistake in one shows up as a mismatch with the other.

use crate::dbc::{ByteOrder, Signal};

/// `width` bits of the payload byte `byte`, starting at bit `shift`, that hold
/// bits `value_shift..` of the signal.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Segment {
    pub byte: u16,
    pub shift: u16,
    pub width: u16,
    pub value_shift: u16,
}

impl Segment {
    pub fn mask(&self) -> u8 {
        (0xffu16 >> (8 - self.width)) as u8
    }
}

/// Splits a signal into per-byte pieces, in payload order.
pub fn segments(signal: &Signal) -> Vec<Segment> {
    let mut out = Vec::new();
    let mut byte = signal.start / 8;
    let mut bit = signal.start % 8;
    let mut left = signal.width;
    match signal.order {
        ByteOrder::Little => {
            while left > 0 {
                let width = left.min(8 - bit);
                out.push(Segment {
                    byte,
                    shift: bit,
                    width,
                    value_shift: signal.width - left,
                });
                left -= width;
                byte += 1;
                bit = 0;
            }
        }
        ByteOrder::Big => {
            while left > 0 {
                let width = left.min(bit + 1);
                left -= width;
                out.push(Segment {
                    byte,
                    shift: bit + 1 - width,
                    width,
                    value_shift: left,
                });
                byte += 1;
                bit = 7;
            }
        }
    }
    out
}

/// Payload bit numbers (`byte * 8 + bit`) from the signal's least to its most
/// significant bit.
pub fn bit_positions(signal: &Signal) -> Vec<u16> {
    let mut position = signal.start;
    let mut out = Vec::with_capacity(signal.width.into());
    for _ in 0..signal.width {
        out.push(position);
        position = match signal.order {
            ByteOrder::Little => position + 1,
            // Big-endian signals run down to bit 0, then to bit 7 of the next byte.
            ByteOrder::Big if position % 8 == 0 => position + 15,
            ByteOrder::Big => position - 1,
        };
    }
    if signal.order == ByteOrder::Big {
        out.reverse();
    }
    out
}
