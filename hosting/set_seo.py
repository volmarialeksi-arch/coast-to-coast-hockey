#!/usr/bin/env python3
"""
Change the page title and the search-engine description of the game file (the <title> tag and the
<meta name="description"> tag near the top) without opening the 37 MB file in an editor.
Only the text inside those two tags changes; every other byte of the file stays exactly as it is.

  python3 set_seo.py coast-to-coast-hockey_43.html --show
  python3 set_seo.py coast-to-coast-hockey_43.html --title "My new title" --description "My new description" --out index.html
  python3 set_seo.py index.html --description "Only the description changes" --in-place

By default the result is written next to the input as <name>.seo.html and the input is not touched.
Use --out to choose the name, or --in-place to overwrite the input.

Notes
  * The two tags are changed where they are. A second <title> or a second description is never added
    (search engines would ignore or misread a duplicate).
  * Google shows roughly the first 60 characters of a title and the first 155-160 characters of a description.
    Longer text works, but the end is cut off in the search results; the tool tells you when you go over.
  * Write plain text. The characters & < > " are stored safely (as &amp; &lt; &gt; &quot;).
"""
import argparse, html, re, sys
from pathlib import Path

TITLE_RE = re.compile(rb'<title>([^<\r\n]*)</title>')
DESC_RE = re.compile(rb'<meta name="description" content="([^"\r\n]*)">')
DESC_MARK = b'name="description"'
TITLE_SOFT_LIMIT = 60
DESC_SOFT_LIMIT = 160


def die(msg):
    sys.exit('STOPPED: ' + msg + '\nNothing was written.')


def locate(raw):
    """Return the byte spans of the title text and of the description text. Exactly one of each, inside <head>."""
    end = raw.find(b'</head>')
    if end < 0:
        die('the end of the <head> section was not found. Is this the Coast to Coast Hockey game file?')
    head = raw[:end]
    if head.count(b'<title') != 1:
        die(f'expected exactly one <title> tag in the head, found {head.count(b"<title")}.')
    if head.count(DESC_MARK) != 1:
        die(f'expected exactly one description tag in the head, found {head.count(DESC_MARK)}.')
    t = list(TITLE_RE.finditer(head))
    d = list(DESC_RE.finditer(head))
    if len(t) != 1:
        die('the <title> tag is not in the expected form <title>text</title>.')
    if len(d) != 1:
        die('the description tag is not in the expected form <meta name="description" content="text">.')
    return t[0].span(1), d[0].span(1)


def esc(text, attribute):
    t = text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
    return t.replace('"', '&quot;') if attribute else t


def plain(name, text):
    t = text.strip()
    if not t:
        die(f'{name} must not be empty.')
    if re.search(r'[\x00-\x1f\x7f]', t):
        die(f'{name} must be one line of plain text (no line breaks or control characters).')
    return t


def read_values(raw):
    (t0, t1), (d0, d1) = locate(raw)
    return html.unescape(raw[t0:t1].decode('utf-8')), html.unescape(raw[d0:d1].decode('utf-8'))


def main():
    ap = argparse.ArgumentParser(description='Change the page title and search description of the game file.', formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument('html', help='the game file')
    ap.add_argument('--show', action='store_true', help='print the current title and description and exit')
    ap.add_argument('--title', help='the new page title (shown as the blue link in Google and in the browser tab)')
    ap.add_argument('--description', help='the new search description (the grey text under the link in Google)')
    ap.add_argument('--out', help='where to write the result')
    ap.add_argument('--in-place', action='store_true', help='overwrite the input file')
    a = ap.parse_args()

    src = Path(a.html)
    if not src.is_file():
        die(f'{src} does not exist.')
    raw = src.read_bytes()
    old_title, old_desc = read_values(raw)

    if a.show:
        print(f'title        ({len(old_title)} characters): {old_title}')
        print(f'description  ({len(old_desc)} characters): {old_desc}')
        return
    if a.title is None and a.description is None:
        die('nothing to change: give --title and/or --description (or use --show).')

    new_title = plain('--title', a.title) if a.title is not None else old_title
    new_desc = plain('--description', a.description) if a.description is not None else old_desc

    (t0, t1), (d0, d1) = locate(raw)
    v_title = esc(new_title, False).encode('utf-8')
    v_desc = esc(new_desc, True).encode('utf-8')
    spans = sorted([(t0, t1, v_title), (d0, d1, v_desc)])
    (s0, e0, v0), (s1, e1, v1) = spans
    assert e0 <= s1
    out_raw = raw[:s0] + v0 + raw[e0:s1] + v1 + raw[e1:]

    # nothing outside the two texts may differ, and both tags must still be found exactly once with the new text
    n_t, n_d = read_values(out_raw)
    assert (n_t, n_d) == (new_title, new_desc), 'the new text was not stored as given'
    assert out_raw[:s0] == raw[:s0] and out_raw[s0 + len(v0):s0 + len(v0) + (s1 - e0)] == raw[e0:s1] and out_raw[len(out_raw) - (len(raw) - e1):] == raw[e1:]
    assert len(out_raw) - len(raw) == (len(v0) - (e0 - s0)) + (len(v1) - (e1 - s1))

    if a.in_place:
        dst = src
    elif a.out:
        dst = Path(a.out)
    else:
        dst = src.with_name(src.stem + '.seo' + src.suffix)
    if dst.resolve() == src.resolve() and not a.in_place:
        die('the output would overwrite the input; use --in-place if that is what you want.')
    dst.write_bytes(out_raw)

    print(f'wrote {dst}  ({len(out_raw):,} bytes)')
    print(f'title        ({len(new_title)} characters): {new_title}' + ('' if new_title != old_title else '   (unchanged)'))
    print(f'description  ({len(new_desc)} characters): {new_desc}' + ('' if new_desc != old_desc else '   (unchanged)'))
    if len(new_title) > TITLE_SOFT_LIMIT:
        print(f'note: the title is {len(new_title)} characters; Google usually cuts titles after about {TITLE_SOFT_LIMIT}.')
    if len(new_desc) > DESC_SOFT_LIMIT:
        print(f'note: the description is {len(new_desc)} characters; Google usually cuts descriptions after about {DESC_SOFT_LIMIT}.')


if __name__ == '__main__':
    main()
