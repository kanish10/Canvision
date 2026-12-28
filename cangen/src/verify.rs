//! Tests generated C against the reference codec.
//!
//! The header is compiled with strict warnings into a small harness. Random
//! frames go in; the harness unpacks each one, packs it again, and sends back
//! the raw values and the repacked bytes, which must match the reference.

use std::fmt::Write as _;
use std::fs;
use std::io::{self, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::thread;

use crate::cgen::{field, generate, stem};
use crate::codec;
use crate::dbc::{Database, Kind, Message};

#[derive(Debug, Default, Clone, PartialEq, Eq)]
pub struct Report {
    pub messages: usize,
    pub signals: usize,
    pub frames: usize,
    /// Signal values compared.
    pub values: usize,
    pub mismatches: Vec<String>,
}

/// xorshift64*: small, seeded, and good enough to fill payloads.
pub struct Random(u64);

impl Random {
    pub fn new(seed: u64) -> Self {
        Self(seed.max(1))
    }

    pub fn next_u64(&mut self) -> u64 {
        self.0 ^= self.0 >> 12;
        self.0 ^= self.0 << 25;
        self.0 ^= self.0 >> 27;
        self.0.wrapping_mul(0x2545_f491_4f6c_dd1d)
    }

    pub fn payload(&mut self, len: u16) -> Vec<u8> {
        (0..len).map(|_| (self.next_u64() >> 56) as u8).collect()
    }
}

/// Payloads for one message: all zeros, all ones, then random ones. For
/// multiplexed messages, random frames take turns selecting each known case,
/// because a wide selector would almost never hit one by chance.
fn payloads(message: &Message, frames: usize, random: &mut Random) -> Vec<Vec<u8>> {
    let mut out = vec![
        vec![0u8; message.len.into()],
        vec![0xffu8; message.len.into()],
    ];
    let cases: Vec<u64> = message
        .signals
        .iter()
        .filter_map(|s| match s.mux {
            crate::dbc::Mux::Case(case) => Some(case),
            _ => None,
        })
        .collect();
    while out.len() < frames.max(2) {
        let mut data = random.payload(message.len);
        if let (Some(selector), false) = (message.selector(), cases.is_empty()) {
            // Leave some frames with a selector that matches no case.
            if out.len() % 8 != 0 {
                let case = cases[out.len() % cases.len()];
                codec::encode_signal(selector, case, &mut data);
            }
        }
        out.push(data);
    }
    out
}

/// Compiles the header for `db` and checks it with `frames` frames per message.
pub fn verify(
    db: &Database,
    skip: &[usize],
    frames: usize,
    seed: u64,
    cc: &str,
    dir: &Path,
) -> io::Result<Report> {
    let messages: Vec<&Message> = db
        .messages
        .iter()
        .enumerate()
        .filter(|(i, m)| !skip.contains(i) && !m.signals.is_empty())
        .map(|(_, m)| m)
        .collect();
    let mut report = Report {
        messages: messages.len(),
        signals: messages.iter().map(|m| m.signals.len()).sum(),
        ..Report::default()
    };
    if messages.is_empty() {
        return Ok(report);
    }
    let binary = build(db, &messages, skip, cc, dir)?;

    let mut random = Random::new(seed);
    let plan: Vec<(usize, Vec<u8>)> = messages
        .iter()
        .enumerate()
        .flat_map(|(i, m)| {
            payloads(m, frames, &mut random)
                .into_iter()
                .map(move |data| (i, data))
        })
        .collect();
    let mut input = Vec::new();
    for (index, data) in &plan {
        input.extend((*index as u16).to_le_bytes());
        input.extend(data);
    }
    let output = run(&binary, input)?;

    let mut cursor = output.as_slice();
    for (index, data) in &plan {
        let message = messages[*index];
        let expected = codec::decode(message, data);
        report.frames += 1;
        for (signal, want) in message.signals.iter().zip(&expected) {
            let got = u64::from_le_bytes(take(&mut cursor)?);
            report.values += 1;
            if got != want.unwrap_or(0) {
                report.mismatches.push(format!(
                    "{}.{}: C read {got:#x}, reference read {want:x?} from {data:02x?}",
                    message.name, signal.name
                ));
            }
        }
        let mut repacked = vec![0; message.len.into()];
        cursor.read_exact(&mut repacked)?;
        let want = codec::encode(message, &expected);
        if repacked != want {
            report.mismatches.push(format!(
                "{}: C packed {repacked:02x?}, reference packed {want:02x?}",
                message.name
            ));
        }
    }
    Ok(report)
}

fn take(cursor: &mut &[u8]) -> io::Result<[u8; 8]> {
    let mut bytes = [0; 8];
    cursor.read_exact(&mut bytes)?;
    Ok(bytes)
}

fn build(
    db: &Database,
    messages: &[&Message],
    skip: &[usize],
    cc: &str,
    dir: &Path,
) -> io::Result<PathBuf> {
    fs::create_dir_all(dir)?;
    fs::write(
        dir.join("dut.h"),
        generate(db, "dut", "the file under test", skip),
    )?;
    let source = dir.join("harness.c");
    fs::write(&source, harness(messages))?;
    let binary = dir.join("harness");
    let result = Command::new(cc)
        .args(["-std=c99", "-O1", "-Wall", "-Wextra", "-Werror"])
        .args(["-Wconversion", "-Wshadow", "-Wpedantic"])
        .args(["-fsanitize=undefined", "-fno-sanitize-recover=all"])
        .arg("-o")
        .arg(&binary)
        .arg(&source)
        .output()?;
    if !result.status.success() {
        let text = String::from_utf8_lossy(&result.stderr).into_owned();
        return Err(io::Error::other(format!(
            "{cc} rejected the header:\n{text}"
        )));
    }
    Ok(binary)
}

fn run(binary: &Path, input: Vec<u8>) -> io::Result<Vec<u8>> {
    let mut child = Command::new(binary)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()?;
    let mut stdin = child.stdin.take().expect("stdin was piped");
    // Write from another thread: the child blocks once its output pipe fills.
    let writer = thread::spawn(move || stdin.write_all(&input));
    let mut output = Vec::new();
    child
        .stdout
        .take()
        .expect("stdout was piped")
        .read_to_end(&mut output)?;
    let status = child.wait()?;
    writer.join().expect("writer thread panicked")?;
    if !status.success() {
        return Err(io::Error::other(format!("harness failed: {status}")));
    }
    Ok(output)
}

fn harness(messages: &[&Message]) -> String {
    let mut out = String::from(
        "#include <stdio.h>\n#include <string.h>\n#include \"dut.h\"\n\n\
         static void put(uint64_t v)\n{\n    int i;\n    for (i = 0; i < 8; i++) {\n        \
         putchar((int)((v >> (8 * i)) & 0xffu));\n    }\n}\n\n\
         int main(void)\n{\n    uint8_t d[64];\n    int low;\n    \
         while ((low = getchar()) != EOF) {\n        int index = low | (getchar() << 8);\n        \
         switch (index) {\n",
    );
    for (index, message) in messages.iter().enumerate() {
        let stem = stem("dut", message);
        let len = message.len;
        let _ = write!(
            out,
            "        case {index}: {{\n            struct {stem} m;\n            \
             memset(&m, 0, sizeof m);\n            if (fread(d, 1, {len}, stdin) != {len}) return 1;\n            \
             {stem}_unpack(&m, d);\n"
        );
        for signal in &message.signals {
            let name = field(signal);
            let _ = match signal.kind {
                Kind::Unsigned => writeln!(out, "            put((uint64_t)m.{name});"),
                Kind::Signed => writeln!(out, "            put((uint64_t)(int64_t)m.{name});"),
                Kind::Float32 | Kind::Float64 => writeln!(
                    out,
                    "            {{ uint64_t v = 0; memcpy(&v, &m.{name}, sizeof m.{name}); put(v); }}"
                ),
            };
        }
        let _ = write!(
            out,
            "            memset(d, 0xa5, sizeof d);\n            {stem}_pack(d, &m);\n            \
             fwrite(d, 1, {len}, stdout);\n            break;\n        }}\n"
        );
    }
    out.push_str(
        "        default:\n            return 2;\n        }\n    }\n    \
         return fflush(stdout) == 0 ? 0 : 1;\n}\n",
    );
    out
}
