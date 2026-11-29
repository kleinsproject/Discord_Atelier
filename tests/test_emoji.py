"""Verify emoji sequences, prefix boundaries, and whitespace without Discord."""

import unittest

from atelier.reactions import split_leading_emojis


class EmojiTests(unittest.TestCase):
    def test_compound_unicode_sequences_are_single_reactions(self):
        for value in ("❤️", "👍🏽", "🇯🇵", "👨‍👩‍👧‍👦", "1️⃣"):
            with self.subTest(emoji=value):
                self.assertEqual(split_leading_emojis(value + "\nいいね"), ([value], "いいね"))

    def test_mixed_prefix_order_deduplication_and_unicode_whitespace(self):
        self.assertEqual(
            split_leading_emojis("\t<:foo:123>🙂\n<a:bar:456>🔥🙂\u3000\r\n本文🙂"),
            (["<:foo:123>", "🙂", "<a:bar:456>", "🔥"], "本文🙂"),
        )

    def test_body_emoji_and_trailing_whitespace_are_preserved(self):
        self.assertEqual(split_leading_emojis("文章🙂\n"), ([], "文章🙂\n"))
        self.assertEqual(split_leading_emojis("🙂 本文 🔥"), (["🙂"], "本文 🔥"))
        self.assertEqual(split_leading_emojis("<:broken>本文"), ([], "<:broken>本文"))

    def test_emoji_only_and_empty_responses(self):
        self.assertEqual(split_leading_emojis("❤️\t🇯🇵\n"), (["❤️", "🇯🇵"], ""))
        self.assertEqual(split_leading_emojis("\n\t "), ([], ""))
        self.assertEqual(split_leading_emojis(""), ([], ""))

