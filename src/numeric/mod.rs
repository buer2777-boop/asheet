//! decimal-v1. Only temporary intermediates use unbounded integers.
use num_bigint::{BigInt, Sign};
use std::cmp::Ordering;
pub type Res<T> = Result<T, &'static str>;
#[derive(Clone, Copy, Debug)]
pub struct Num {
    c: i128,
    e: i32,
    pub(crate) places: u8,
}
#[derive(Default, Clone, Copy, Debug)]
pub struct Stats {
    pub integer: u64,
    pub fixed: u64,
    pub division: u64,
    pub wide: u64,
    pub alignment: u64,
}
#[derive(Default)]
pub struct Engine {
    pub auto: bool,
    pub stats: Stats,
}

fn pow(n: i32) -> BigInt {
    BigInt::from(10).pow(n as u32)
}
fn digits(x: &BigInt) -> i32 {
    x.magnitude().to_str_radix(10).len() as i32
}
fn parts(s: &str) -> Res<(&str, &str)> {
    if s.len() > 512 {
        return Err("LIMIT_EXCEEDED");
    }
    let t = s.strip_prefix(['+', '-']).unwrap_or(s);
    let (a, b) = match t.split_once('.') {
        Some((a, b)) if !b.is_empty() => (a, b),
        Some(_) => return Err("INVALID_VALUE"),
        None => (t, ""),
    };
    if a.is_empty() || !a.bytes().chain(b.bytes()).all(|c| c.is_ascii_digit()) {
        return Err("INVALID_VALUE");
    }
    Ok((a.trim_start_matches('0'), b))
}
pub fn integer(s: &str) -> Res<i64> {
    parts(s)?;
    if s.contains('.') {
        return Err("INVALID_VALUE");
    }
    s.parse().map_err(|_| "INPUT_OUT_OF_RANGE")
}
pub fn coefficient(s: &str, p: u8, k: u8) -> Res<i128> {
    if !(1..=34).contains(&p) || k > p {
        return Err("INVALID_DECIMAL_TYPE");
    }
    let (a, b) = parts(s)?;
    if b.len() > k as usize {
        return Err("SCALE_EXCEEDED");
    }
    if a.len() > (p - k) as usize {
        return Err("PRECISION_EXCEEDED");
    }
    let x = a
        .bytes()
        .chain(b.bytes())
        .fold(0i128, |v, c| v * 10 + i128::from(c - b'0'))
        * 10i128.pow(k as u32 - b.len() as u32);
    Ok(if s.starts_with('-') { -x } else { x })
}
impl Num {
    pub fn zero() -> Self {
        Self {
            c: 0,
            e: 0,
            places: 0,
        }
    }
    pub(crate) fn input(c: i128, k: u8) -> Self {
        Self::normalize(c, -i32::from(k), k).unwrap()
    }
    pub fn literal(s: &str) -> Res<Self> {
        let (a, b) = parts(s)?;
        let raw = format!("{a}{b}");
        let significant = raw.trim_start_matches('0');
        let digits = significant.trim_end_matches('0');
        if digits.len() > 34 {
            return Err("PRECISION_EXCEEDED");
        }
        let c = digits.parse::<i128>().unwrap_or(0);
        Self::normalize(
            if s.starts_with('-') { -c } else { c },
            (significant.len() - digits.len()) as i32 - b.len() as i32,
            b.len().min(34) as u8,
        )
    }
    fn normalize(mut c: i128, mut e: i32, places: u8) -> Res<Self> {
        if c == 0 {
            return Ok(Self {
                places,
                ..Self::zero()
            });
        }
        while c % 10 == 0 {
            c /= 10;
            e += 1
        }
        let adj = e + c.unsigned_abs().ilog10() as i32;
        if adj > 308 {
            return Err("NUMERIC_OVERFLOW");
        }
        if adj < -308 {
            return Err("NUMERIC_UNDERFLOW");
        }
        Ok(Self { c, e, places })
    }
    pub fn negate(self) -> Self {
        Self { c: -self.c, ..self }
    }
    pub fn compare(self, b: Self) -> Ordering {
        let e = self.e.min(b.e);
        (self.c * pow(self.e - e)).cmp(&(b.c * pow(b.e - e)))
    }
    pub fn round(self, n: i32) -> Res<Self> {
        if !(-34..=34).contains(&n) {
            return Err("INVALID_ROUND_DIGITS");
        }
        let places = n.max(0) as u8;
        if self.e >= -n {
            return Ok(Self { places, ..self });
        }
        let diff = -n - self.e;
        if diff > 34 {
            return Self::normalize(0, 0, places);
        }
        let d = 10i128.pow(diff as u32);
        let q = self.c / d
            + if (self.c % d).abs() * 2 >= d {
                self.c.signum()
            } else {
                0
            };
        Self::normalize(q, -n, places)
    }
    // Only the final quotient is rounded. The sign is restored after tie handling.
    fn wide(mut n: BigInt, mut d: BigInt, mut e: i32, places: u8, division: bool) -> Res<Self> {
        if n.sign() == Sign::NoSign {
            return Self::normalize(0, 0, places);
        }
        let mut order = digits(&n) - digits(&d);
        if division
            && n.magnitude() * pow((-order).max(0)).magnitude()
                < d.magnitude() * pow(order.max(0)).magnitude()
        {
            order -= 1
        }
        let shift = if division {
            33 - order
        } else {
            (33 - order).min(0)
        };
        n *= pow(shift.max(0));
        d *= pow((-shift).max(0));
        e -= shift;
        let mut q = &n / &d;
        let twice = (&n % &d).magnitude() * 2u32;
        if twice > *d.magnitude() || (twice == *d.magnitude() && q.bit(0)) {
            q += if n.sign() == d.sign() { 1 } else { -1 };
        }
        Self::normalize(i128::try_from(q).expect("rounded to 34 digits"), e, places)
    }
    pub fn render(self) -> String {
        let mut s = self.c.unsigned_abs().to_string();
        let places = i32::from(self.places).max(-self.e);
        s.push_str(&"0".repeat((self.e + places) as usize));
        if places > 0 {
            let k = places as usize;
            if s.len() <= k {
                s = format!("{:0>width$}", s, width = k + 1)
            }
            s.insert(s.len() - k, '.');
        }
        if self.c < 0 {
            s.insert(0, '-')
        }
        s
    }
    fn as_int(self) -> Option<i64> {
        if self.e < 0 || self.places > 0 {
            return None;
        }
        i64::try_from(self.c)
            .ok()?
            .checked_mul(10i64.checked_pow(self.e as u32)?)
    }
    pub(crate) fn fixed_units(self, places: u8) -> Option<i128> {
        if self.places != places || self.e < -i32::from(places) {
            return None;
        }
        self.aligned(-i32::from(places))
    }
    fn aligned(self, e: i32) -> Option<i128> {
        self.c.checked_mul(10i128.checked_pow((self.e - e) as u32)?)
    }
}
impl Engine {
    pub fn binary(&mut self, op: char, a: Num, b: Num) -> Res<Num> {
        let (e, places) = match op {
            '+' | '-' => (a.e.min(b.e), a.places.max(b.places)),
            '*' => (a.e + b.e, (a.places + b.places).min(34)),
            '/' => {
                if b.c == 0 {
                    return Err("DIV_BY_ZERO");
                }
                self.stats.division += 1;
                return Num::wide(a.c.into(), b.c.into(), a.e - b.e, 0, true);
            }
            _ => return Err("INVALID_FORMULA"),
        };
        if self.auto {
            if let (Some(x), Some(y)) = (a.as_int(), b.as_int()) {
                let value = match op {
                    '+' => x.checked_add(y),
                    '-' => x.checked_sub(y),
                    _ => x.checked_mul(y),
                };
                if let Some(v) = value {
                    self.stats.integer += 1;
                    return Ok(Num::input(v.into(), 0));
                }
            }
            let val = if op == '*' {
                a.c.checked_mul(b.c)
            } else {
                a.aligned(e).zip(b.aligned(e)).and_then(|(x, y)| {
                    if op == '+' {
                        x.checked_add(y)
                    } else {
                        x.checked_sub(y)
                    }
                })
            };
            if let Some(c) = val {
                self.stats.fixed += 1;
                let shift = (c.unsigned_abs().checked_ilog10().unwrap_or(0)).saturating_sub(33);
                let d = 10i128.pow(shift);
                let mut q = c / d;
                let r = (c % d).abs() * 2;
                if r > d || (r == d && q % 2 != 0) {
                    q += c.signum()
                }
                return Num::normalize(q, e + shift as i32, places);
            }
        }
        let n = if op == '*' {
            self.stats.wide += 1;
            BigInt::from(a.c) * b.c
        } else {
            self.stats.alignment += 1;
            let x = a.c * pow(a.e - e);
            let y = b.c * pow(b.e - e);
            if op == '+' { x + y } else { x - y }
        };
        Num::wide(n, 1.into(), e, places, false)
    }
}
