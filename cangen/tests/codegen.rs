use std::path::PathBuf;
use std::process::Command;

use cangen::codec::{decode, encode, to_physical};
use cangen::dbc::{parse, Database};
use cangen::{cgen, layout, verify};

const TRICKY: &str = include_str!("data/tricky.dbc");
const CANVISION: &str = include_str!("../canvision.dbc");

fn scratch(name: &str) -> PathBuf {
    let dir = PathBuf::from(env!("CARGO_TARGET_TMPDIR")).join(name);
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

/// Compiles and runs a C program that includes the header generated for `db`.
fn run_c(name: &str, db: &Database, main: &str) -> String {
    let dir = scratch(name);
    std::fs::write(dir.join("t.h"), cgen::generate(db, "t", "test", &[])).unwrap();
    let source = format!("#include <stdio.h>\n#include \"t.h\"\nint main(void) {{ {main} }}\n");
    std::fs::write(dir.join("t.c"), source).unwrap();
    let built = Command::new("cc")
        .args(["-std=c99", "-Wall", "-Wextra", "-Werror", "-o", "t", "t.c"])
        .current_dir(&dir)
        .output()
        .unwrap();
    assert!(
        built.status.success(),
        "{}",
        String::from_utf8_lossy(&built.stderr)
    );
    let ran = Command::new(dir.join("t")).output().unwrap();
    String::from_utf8(ran.stdout).unwrap()
}

#[test]
fn reference_codec_matches_hand_worked_frames() {
    let db = parse(TRICKY);
    // Bits 3..0 of byte 0, then all of byte 1: 0xFFE is -2, and -2 * 0.5 - 10 = -11.
    let data = [0x0f, 0xfe, 0x12, 0x34, 0x56, 0x78, 0x9a, 0];
    let raws = decode(&db.messages[0], &data);
    assert_eq!(raws[0], Some(-2i64 as u64));
    assert_eq!(raws[1], Some(0x12_3456_789a));
    assert_eq!(
        to_physical(&db.messages[0].signals[0], raws[0].unwrap()),
        -11.0
    );
}

#[test]
fn both_layout_views_agree_on_every_position() {
    let mut signal = parse(TRICKY).messages[4].signals[0].clone();
    for order in [cangen::dbc::ByteOrder::Little, cangen::dbc::ByteOrder::Big] {
        for start in 0..64 {
            for width in 1..=64 {
                (signal.order, signal.start, signal.width) = (order, start, width);
                let mut from_segments = vec![0; width.into()];
                for s in layout::segments(&signal) {
                    for i in 0..s.width {
                        from_segments[usize::from(s.value_shift + i)] = s.byte * 8 + s.shift + i;
                    }
                }
                assert_eq!(
                    from_segments,
                    layout::bit_positions(&signal),
                    "{order:?} {start}|{width}"
                );
            }
        }
    }
}

#[test]
fn encode_reverses_decode() {
    let db = parse(TRICKY);
    let mut random = verify::Random::new(7);
    for message in &db.messages {
        for _ in 0..200 {
            let raws = decode(message, &random.payload(message.len));
            assert_eq!(
                decode(message, &encode(message, &raws)),
                raws,
                "{}",
                message.name
            );
        }
    }
}

#[test]
fn generated_c_matches_the_reference() {
    for (name, text) in [("tricky", TRICKY), ("canvision", CANVISION)] {
        let db = parse(text);
        let report = verify::verify(&db, &[], 2000, 1, "cc", &scratch(name)).unwrap();
        assert_eq!(report.mismatches, Vec::<String>::new());
        assert!(report.frames >= 2000 * report.messages);
    }
}

#[test]
fn packing_cannot_disturb_neighbouring_signals() {
    let db = parse(TRICKY);
    // Page is 4 bits wide; 0x1f must not leak into Always.
    let out = run_c(
        "leak",
        &db,
        "struct t_muxed m = {0}; uint8_t d[8]; m.page = 0x1f; m.always = 0; \
         t_muxed_pack(d, &m); printf(\"%02x\", d[0]); return 0;",
    );
    assert_eq!(out, "0f");
}

#[test]
fn conversions_round_and_saturate() {
    let db = parse(TRICKY);
    // Crosses: 12 bits signed, x0.5 -10, so the bus can carry -1034..1013.5.
    let out = run_c(
        "convert",
        &db,
        "float zero = 0.0f; \
         printf(\"%d \", t_motorola_crosses_from_phys(-11.0f)); \
         printf(\"%d \", t_motorola_crosses_from_phys(-10.8f)); \
         printf(\"%d \", t_motorola_crosses_from_phys(1e9f)); \
         printf(\"%d \", t_motorola_crosses_from_phys(-1e9f)); \
         printf(\"%d \", t_motorola_crosses_from_phys(zero / zero)); \
         printf(\"%.1f\", (double)t_motorola_crosses_to_phys(-2)); return 0;",
    );
    assert_eq!(out, "-2 -2 2047 -2048 -2048 -11.0");
}

#[test]
fn named_values_become_unique_macros() {
    let header = cgen::generate(&parse(TRICKY), "t", "test", &[]);
    for line in [
        "#define T_MOTOROLA_CROSSES_ON (1)",
        "#define T_MOTOROLA_CROSSES_ON_2 (2)", // "On" and "on" are the same in C
        "#define T_MOTOROLA_CROSSES_NOT_AVAILABLE (-1)",
    ] {
        assert!(header.contains(line), "missing {line}");
    }
}

#[test]
fn header_is_valid_cpp() {
    let dir = scratch("cpp");
    std::fs::write(
        dir.join("t.hpp"),
        cgen::generate(&parse(TRICKY), "t", "test", &[]),
    )
    .unwrap();
    std::fs::write(dir.join("t.cpp"), "#include \"t.hpp\"\n").unwrap();
    let built = Command::new("c++")
        .args([
            "-std=c++17",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-fsyntax-only",
            "t.cpp",
        ])
        .current_dir(&dir)
        .output()
        .unwrap();
    assert!(
        built.status.success(),
        "{}",
        String::from_utf8_lossy(&built.stderr)
    );
}

#[test]
fn checked_in_header_is_up_to_date() {
    let fresh = cgen::generate(&parse(CANVISION), "cv", "canvision.dbc", &[]);
    assert_eq!(
        fresh,
        include_str!("../generated/canvision_can.h"),
        "run cangen gen again"
    );
}
