# Parent portal, audit devices and places, student card: implementation plan

**Goal:** a view-only parent portal, device and place in the audit log, the ID card for students and parents.

**Architecture:** `Membership` learns `is_parent` / `is_parent_only`; a new model-less app `apps.family` serves the
children of the signed-in parent from the `StudentGuardian` links. `apps.audit.devices` and `apps.audit.places`
turn the request context into a device label and a city.

**Tech stack:** Django REST, `maxminddb` with the DB-IP City Lite file; React, TanStack Query.

**Spec:** `docs/superpowers/specs/2026-12-20-parents-devices-student-card-design.md`

## Global constraints
See "Constraints" in the spec. `openapi.yaml` is regenerated with `DATABASE_URL= manage.py spectacular --lang en`.

## Review focus
1. A parent asks for a child who is not theirs, or of another school → 404.
2. A parent is also a teacher → staff rights unchanged, mail still reachable, never locked out by "suspend".
3. Someone with `students.access` tries to reset a staff account through a parent record → refused.
4. Staff announcements and staff-wide mail must not reach parents.
5. A forged or malformed `X-Device` header, a private or missing IP → readable log, no error.

## Tasks
### 1. Audit log: device and place
- [ ] Tests `apps/audit/tests/test_devices.py`, `test_places.py`, `test_audit_api.py`
- [ ] `audit/devices.py`: `describe_device(user_agent: str, hints: str = "") -> str`
- [ ] `audit/places.py`: `locate(ip: str | None) -> Place(city, country)`; setting `GEOIP_PATH`
- [ ] `RequestContext.device_hints` from `X-Device`; `AuditLog.device/city/country`; serializer fills older entries
- [ ] `Dockerfile` stage fetching the location file; CORS header; commit

### 2. Parent role, sign-ins and audiences
- [ ] Tests `apps/people/tests/test_parent_sign_ins.py`
- [ ] `Membership.is_parent`, `is_parent_only`; `MembershipQuerySet.staff()/students()/parents_only()`
- [ ] `HasSchoolPermission` refuses parent-only accounts unless `parent_access` names the action
- [ ] `give_guardian_login`, `suspend_guardian_login`, revocation in `unlink_guardian`
- [ ] `POST/DELETE /students/{id}/guardians/{link_id}/login/`; sign-in desk filter `who=parents`
- [ ] `Announcement.for_parents`; mail, notifications and member counts use the new audiences; commit

### 3. Parent portal API
- [ ] Tests `apps/family/tests/test_family.py`
- [ ] `GET /children/`, `/children/{id}/attendance/`, `/results/`, `/homework/`, `/card/`; `GET /my-card/`
- [ ] Commit

### 4. Frontend
- [ ] `X-Device` header; audit page columns, details and filters
- [ ] Parent sign-in on the student page, sign-in desk tab, announcement checkbox
- [ ] `features/family`: home, child page (attendance, results, homework, card); `my-card` page; menu
- [ ] Unit tests, lint, types, build; check in the browser; commit
