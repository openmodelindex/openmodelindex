"""Tests for the QR encoder (omi_qr.py). No external tools.

The vectors below are matrices whose PNG renderings were decoded back to the input by zbar 0.23
(zbarimg --raw -Sbinary) when this test was written, together with 76 other strings covering
versions 1 to 10 and all eight masks forced one by one.
"""
import hashlib
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "lib"))
import omi_qr as Q  # noqa: E402

VECTORS = [
    ("a", 21, "2e7add7dfd3288d4ed23295399f43abf38be57f9a3df265ce870eb6fa468237e"),
    ("bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4", 29,
     "11d3989a41b272442fa4b927c27a394928bd880ed63765009e65424561e829d8"),
    ("4AdUndXHHZ6cfufTMvppY6JwXNouMBzSkbLYfpAV5Usx3skxNgYeYTRj5UzqtReoS44qo9mtmXCqY45DJ852K5Jv2684Rge", 41,
     "155dd73c080ce97207105e7bb1a927b435c55a27b216c6e5078bdfa24db6c815"),
    ("x" * 213, 57, "f673820bb5ccd3f0f6035d879c98fa30d6d1f03153cace0b9a23da4e0a681a53"),
]


def digest(m):
    return hashlib.sha256("".join("1" if v else "0" for row in m for v in row).encode()).hexdigest()


class QR(unittest.TestCase):
    def test_vectors(self):
        for text, size, want in VECTORS:
            with self.subTest(text=text[:12]):
                m = Q.encode(text)
                self.assertEqual(len(m), size)
                self.assertEqual(digest(m), want)

    def test_finder_patterns_and_timing(self):
        m = Q.encode("bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4")
        s = len(m)
        for ox, oy in ((0, 0), (s - 7, 0), (0, s - 7)):
            for y in range(7):
                for x in range(7):
                    ring = max(abs(x - 3), abs(y - 3))
                    self.assertEqual(m[oy + y][ox + x], ring != 2)
        for i in range(8, s - 8):
            self.assertEqual(m[6][i], i % 2 == 0)
            self.assertEqual(m[i][6], i % 2 == 0)
        self.assertTrue(m[s - 8][8])  # dark module

    def test_format_bits_decode_to_level_m(self):
        m = Q.encode("hello")
        bits = 0
        for i in range(6):
            bits |= m[i][8] << i
        bits |= m[7][8] << 6 | m[8][8] << 7 | m[8][7] << 8
        for i in range(9, 15):
            bits |= m[8][14 - i] << i
        data = (bits ^ 0x5412) >> 10
        self.assertEqual(data >> 3, 0)  # error correction level M

    def test_too_long_refused(self):
        with self.assertRaises(Q.QRError):
            Q.encode("x" * 214)

    def test_svg_is_inert(self):
        out = Q.svg("abc", label="<script>")
        self.assertTrue(out.startswith("<svg"))
        self.assertNotIn("<script>", out)
        self.assertIn("&lt;script&gt;", out)


if __name__ == "__main__":
    unittest.main()
