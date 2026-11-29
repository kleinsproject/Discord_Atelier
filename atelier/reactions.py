# utils/emoji.py
import re
import emoji

def split_leading_emojis(text: str) -> tuple[list[str], str]:
    """先頭の絵文字列を出現順に切り出し、残った本文の先頭の空白を除去する。"""
    unicode_at = {item['match_start']: item for item in emoji.emoji_list(text)}
    reactions = []
    position = 0
    while position < len(text):
        if text[position].isspace():
            position += 1
            continue
        custom = re.match(r'<a?:\w+:\d+>', text[position:])
        if custom:
            reactions.append(custom.group())
            position += custom.end()
        elif position in unicode_at:
            item = unicode_at[position]
            reactions.append(item['emoji'])
            position = item['match_end']
        else:
            break
    # Consume repeated emoji too, but add each Discord reaction only once.
    return list(dict.fromkeys(reactions)), text[position:]
