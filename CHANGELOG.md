# Changelog

What each update run changed, written by `scripts/11_update.py` from the sheets it rebuilt. Newest first.

## 2026-08-18

4 reports newly published, published 18 August 2026: one inspection of St Andrew's
RC Primary School and ELCC, Falkirk Council.
The dataset now holds 1,148 inspection events (down 23); 9,149 grades (up 16);
3,873 schools on the register (down 6); 874 schools inspected (up 1).
3 published reports are listed by no school on the register and stay outside the
dataset; `data/raw/unlisted_reports.csv` says which.

The event count fell because 25 documents stopped being events of their own. Their
file names end in the school's node id rather than a date and their covers state no
publication date, so they had none, and a dateless document could only group with
the other dateless documents of the same school. They now take the date the school's
page states beside the download link, which puts each of them back with the visit it
belongs to: 20 of those visits gained a precise inspection date with them, and every
event in the sheet now has a publication date.
