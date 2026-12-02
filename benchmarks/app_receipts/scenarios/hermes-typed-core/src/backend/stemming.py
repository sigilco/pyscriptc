# SPDX-License-Identifier: Apache-2.0


def stem_word(word: str) -> str:
    if len(word) > 4 and word.endswith("es"):
        return word[:-2]
    if len(word) > 3 and word.endswith("s"):
        return word[:-1]
    return word


def stem_query(text: str) -> str:
    return " ".join([stem_word(word) for word in text.split()])
