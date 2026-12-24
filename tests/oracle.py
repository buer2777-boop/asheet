"""Deterministic decimal-v1 oracle. stdout is consumed by numeric_differential."""
import decimal as d
import random
import sys

rng = random.Random(20261224)
ctx = d.getcontext()
ctx.prec = 34
ctx.rounding = d.ROUND_HALF_EVEN
D = d.Decimal

def operand():
    if rng.randrange(16) == 0:
        return "0"
    digits = rng.choice([1, 4, 16, 19, 32, 34, 34])
    n = rng.randrange(10**(digits-1), 10**digits)
    exponent = rng.choice([0, -2, -digits, rng.randint(-308, 308)-digits+1])
    return format(D(rng.choice([1,-1])*n).scaleb(exponent), "f")

def render(n, places):
    if n and n.adjusted() > 308:
        return "NUMERIC_OVERFLOW"
    if n and n.adjusted() < -308:
        return "NUMERIC_UNDERFLOW"
    a, _, b = format(n or D(0), "f").partition(".")
    b = b.rstrip("0").ljust(places,"0")
    return a + ("."+b if b else "")

def scale(s):
    return min(34,len(s.partition(".")[2]))

for _ in range(int(sys.argv[1])):
    x, y = operand(), operand()
    a, b = D(x), D(y)
    k = max(scale(x),scale(y))
    r = rng.randint(-34,34)
    with d.localcontext() as tmp:
        tmp.prec = 700
        rounded = a.quantize(D(1).scaleb(-r),rounding=d.ROUND_HALF_UP)
    print(x,y,render(a+b,k),render(a-b,k),render(a*b,min(34,scale(x)+scale(y))),
          render(a/b,0) if b else "DIV_BY_ZERO",int(a.compare(b)),r,render(rounded,max(r,0)))
