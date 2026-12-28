//! `cangen` turns a CAN interface definition (a DBC file) into embedded C.
//!
//! Pipeline: [`dbc`] parses the file, [`check`] rejects definitions that would
//! produce wrong code, [`cgen`] emits a header, and [`verify`] compiles that
//! header and compares it with [`codec`], a separate bit-by-bit decoder.
//! [`diff`] compares two versions of an interface and reports breaking changes.

pub mod cgen;
pub mod check;
pub mod codec;
pub mod dbc;
pub mod diff;
pub mod layout;
pub mod verify;
