use asheet::numeric::{self, Engine, Num};
fn run(e: &mut Engine, op: &str, x: &str, y: &str) -> numeric::Res<String> {
    let n = Num::literal;
    let a = n(x)?;
    let result = match op {
        "integer" => return numeric::integer(x).map(|v| v.to_string()),
        "decimal" => {
            numeric::coefficient(x, 5, 2)?;
            a.round(2)?
        }
        "round" => a.round(y.parse().unwrap())?,
        "round-first" => e.binary('+', a.round(2)?, n(y)?.round(2)?)?,
        "sum-first" => e.binary('+', a, n(y)?)?.round(2)?,
        "sum" => {
            let v = e.binary('+', a, n(y)?)?;
            e.binary('+', v, a.negate())?
        }
        "cancel" => {
            let v = e.binary('+', a, a.negate())?;
            e.binary('+', v, n(y)?)?
        }
        "compare" => return Ok(format!("{:?}", a.compare(n(y)?))),
        "keys" => return Ok((x == y).to_string()),
        _ => e.binary(op.chars().next().unwrap(), a, n(y)?)?,
    };
    Ok(result.render())
}
#[test]
fn manual() {
    let cases: Vec<[String; 5]> =
        serde_json::from_str(include_str!("vectors/decimal-v1.json")).unwrap();
    for auto in [false, true] {
        let mut e = Engine {
            auto,
            ..Default::default()
        };
        for [id, op, a, b, expected] in &cases {
            if op.starts_with('M') {
                continue;
            }
            assert_eq!(
                run(&mut e, op, a, b).unwrap_or_else(str::to_string),
                *expected,
                "{id}: {a} {op} {b}"
            );
        }
        assert!(e.stats.wide > 0);
        if auto {
            assert!(e.stats.fixed > 0)
        }
    }
}
#[test]
fn bounds() {
    for s in [
        "+", "1e3", " 0", "1 ", "1,2", "NaN", "Infinity", ".5", "1.", "０", "1.0",
    ] {
        assert!(numeric::integer(s).is_err())
    }
    assert_eq!(numeric::integer("-9223372036854775808"), Ok(i64::MIN));
    assert_eq!(
        numeric::integer("-9223372036854775809"),
        Err("INPUT_OUT_OF_RANGE")
    );
    assert_eq!(numeric::coefficient("1.2", 5, 2), Ok(120));
    assert_eq!(
        Num::literal(&"0".repeat(513)).unwrap_err(),
        "LIMIT_EXCEEDED"
    );
    assert_eq!(Num::zero().round(35).unwrap_err(), "INVALID_ROUND_DIGITS");
}
