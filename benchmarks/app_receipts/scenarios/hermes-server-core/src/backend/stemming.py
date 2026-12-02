# SPDX-License-Identifier: Apache-2.0


def stem_query(text):
    import snowballstemmer

    stemmer = snowballstemmer.stemmer("english")
    return " ".join(stemmer.stemWords(text.split()))
