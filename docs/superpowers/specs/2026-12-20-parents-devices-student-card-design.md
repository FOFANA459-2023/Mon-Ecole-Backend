# Parent portal, devices and places in the audit log, student card

Approved by the client on 2026-12-20. Covers both repositories.

## Why
Families follow their own children without calling the school. The Director can spot an account used from an
unexpected device or place. Students and parents can see the school ID card, not only staff.

## What
**Parent portal (view only)**
- The school creates the sign-in on the student's page, next to the parent: a username and a temporary password,
  shown once and valid 30 days, as for students. No email is needed.
- A parent sees a card per child, then that child's attendance, published marks and averages by term, homework,
  ID card, and the school news meant for parents.
- Never shown: marks not published, other children, staff notes (the note on an absence included), fees.
- Unlinking a parent from a student ends their access to that child at once. With no child left, the sign-in stops.
- Someone who already signs in as staff keeps that one account and gains "My children".

**Audit log**
- Two new columns: device ("Samsung SM-A145F · Android 14 · Chrome") and approximate place ("Conakry, Guinea").
  The full details are shown when an entry is opened. Older entries are filled in when they are read.
- Websites cannot read the personal name of a device; an iPhone only says "iPhone".
- The place comes from the IP address, looked up in a file on our own server. No GPS, nobody is asked anything.
- The filters list every area and action the log records.

**Student ID**
- Numbers and printed cards stay as they are. The card is also shown in the student's space and the parent portal.

## Not included
Fees for parents, messages between parents and school, GPS, QR codes.

## Approaches
1. *Parent as a fixed, closed role, children worked out from the parent links at every request* (chosen): nothing
   to keep in step, and unlinking acts at once.
2. *Permission codes for parents*: rejected, a school could widen them by mistake from the roles page.
3. *A third-party location service*: rejected, it would send people's addresses to another company.
4. *GPS*: offered to the client, who chose the approximate place.

## Constraints
- French and English; logo colours only. Committed on `develop`, not pushed. Deploy the backend first.
- A parent-only account is refused everywhere unless a view opens itself to parents, as for students.
- Nobody who gives parents their sign-in may reset a staff member's password that way.
- Without the location file, everything works and the place stays empty.
