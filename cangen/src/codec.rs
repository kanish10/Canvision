//! The reference codec: slow, one bit at a time, and written separately from
//! the generator so that the two can check each other.
//!
//! Raw values are `u64` bit patterns. Signed values are sign-extended to 64
//! bits; floats are their IEEE bit pattern.

use crate::dbc::{Kind, Message, Mux, Signal};
use crate::layout::bit_positions;

pub fn decode_signal(signal: &Signal, data: &[u8]) -> u64 {
    let mut raw = 0u64;
    for (i, position) in bit_positions(signal).into_iter().enumerate() {
        let bit = data[usize::from(position / 8)] >> (position % 8) & 1;
        raw |= u64::from(bit) << i;
    }
    let negative = signal.width > 0 && raw >> (signal.width - 1) & 1 == 1;
    if signal.kind == Kind::Signed && negative && signal.width < 64 {
        raw |= u64::MAX << signal.width;
    }
    raw
}

pub fn encode_signal(signal: &Signal, raw: u64, data: &mut [u8]) {
    for (i, position) in bit_positions(signal).into_iter().enumerate() {
        let mask = 1u8 << (position % 8);
        let byte = &mut data[usize::from(position / 8)];
        if raw >> i & 1 == 1 {
            *byte |= mask;
        } else {
            *byte &= !mask;
        }
    }
}

/// Whether `signal` is present in a frame with this payload.
pub fn is_active(message: &Message, signal: &Signal, data: &[u8]) -> bool {
    match (signal.mux, message.selector()) {
        (Mux::Case(case), Some(selector)) => decode_signal(selector, data) == case,
        (Mux::Case(_), None) => false,
        _ => true,
    }
}

/// Raw value of every signal, in definition order; `None` when multiplexed out.
pub fn decode(message: &Message, data: &[u8]) -> Vec<Option<u64>> {
    message
        .signals
        .iter()
        .map(|s| is_active(message, s, data).then(|| decode_signal(s, data)))
        .collect()
}

/// Builds a payload from raw values. Bits that no active signal owns are zero.
pub fn encode(message: &Message, raws: &[Option<u64>]) -> Vec<u8> {
    let mut data = vec![0; message.len.into()];
    for (signal, raw) in message.signals.iter().zip(raws) {
        if let Some(raw) = raw {
            encode_signal(signal, *raw, &mut data);
        }
    }
    data
}

/// Raw value in engineering units.
pub fn to_physical(signal: &Signal, raw: u64) -> f64 {
    let value = match signal.kind {
        Kind::Unsigned => raw as f64,
        Kind::Signed => raw as i64 as f64,
        Kind::Float32 => f64::from(f32::from_bits(raw as u32)),
        Kind::Float64 => f64::from_bits(raw),
    };
    value * signal.factor + signal.offset
}
