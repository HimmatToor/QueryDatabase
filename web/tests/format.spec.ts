// Logic tests that need no browser (Playwright runs them in Node).
import { expect, test } from "@playwright/test";
import { bytes, ms, signedMs, speedup } from "../src/lib/format";

test.describe.configure({ mode: "parallel" });

test("milliseconds choose units and precision", () => {
  expect(ms(0)).toBe("0 ms");
  expect(ms(3.14159)).toBe("3.14 ms");
  expect(ms(42.42)).toBe("42.4 ms");
  expect(ms(420)).toBe("420 ms");
  expect(ms(4200)).toBe("4.20 s");
  expect(ms(42_000)).toBe("42.0 s");
  expect(ms(null)).toBe("–");
  expect(signedMs(-1500)).toBe("−1.50 s");
});

test("bytes and speedups", () => {
  expect(bytes(null)).toBe("Unlimited");
  expect(bytes(512)).toBe("512 B");
  expect(bytes(5.5 * 1024 * 1024)).toBe("5.5 MB");
  expect(speedup(1.234)).toBe("1.23×");
  expect(speedup(23.1)).toBe("23.1×");
  expect(speedup(140)).toBe("140×");
});
