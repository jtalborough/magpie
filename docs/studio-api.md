# Studio accounts and cabinet installation

Studio uses the existing human session and selected workspace. The account ID comes from
authentication. A username is a display preference. Signing in leaves browser data alone.

| Data | Who can read it | Who can change it |
| --- | --- | --- |
| Username and My bins | The user across their workspaces | That user |
| Cabinet plan and link choices | Its author in the selected workspace | Its author until installation |
| Installed cabinet, labels and linked bin IDs | Workspace members | Workspace owners, admins and members through Places |

Viewers can save private designs. Agent credentials and devices have no Studio account.
With authentication off, the public `/studio` page can use the offline designer. The
account status remains signed out. The optional `/studio/print` page reads only the local
`static/studio-print.html` asset. It returns 404 when absent. The browser runs this
isolated page without network access or access to the parent origin.

## Private records

- `GET /studio/me` returns `signed_in`, `username`, `workspace_id`, `can_edit` and
  `designer` availability. `PUT /studio/me` accepts `username`, up to 80 characters.
- `GET /studio/bins` returns a version 4 Studio list with an integer `revision`.
  `PUT /studio/bins` replaces that list using the revision just read. A new list
  starts at 0. Keep the printed key, three-word name, dimensions, marking mode
  and magnet option together. Home and planned positions may change.
- `POST /studio/plans` accepts a `name` of up to 120 characters, a
  `magpie-cabinet-v1` object in `plan` and optional `links`. The `deep` guide
  option requires an open frame. The design's print selection does not exclude
  drawers or bins from the managed cabinet.
- `GET /studio/plans` returns summaries in `plans`. `GET /studio/plans/{id}`
  returns the full record. `PUT /studio/plans/{id}` requires the current
  `revision`. A rename preserves omitted links. Review links when changing
  the layout. Send an explicit empty array to clear them.

Each link has `row`, `bay`, `bin` and `key`. Indices start at zero. Count rows
from the bottom and bays from the left. The bin index refers to the ordered
`bins` array in that bay. Choose an existing My bins key of the same width,
depth and height. The server never guesses matches from names or dimensions.

## Add to Places

1. Send `POST /studio/plans/{id}/preview` with `{}` for a root cabinet, or
   `{"parent_id":"workshop"}` for an existing parent. Show the selected workspace,
   parent, counts and shared visibility before asking the user to confirm.
2. After confirmation, send `POST /studio/plans/{id}/confirm` with the same
   `parent_id` and returned `token`. The preview covers the user, workspace,
   plan, both revisions and target parent. On a conflict, reload and preview again.
3. Use the returned `root_id` at `/storage?view=places&location=<encoded-id>`.
   If the response is lost, retry the same request. A completed installation
   returns `created: false` and the original cabinet ID. Save a new design for
   another build. Manage the existing cabinet in Places.

The transaction creates a cabinet, shelves for rows, organizers for bays,
drawers and inventory destinations for bins. Bin `col` and `row` count from
the front left of the drawer. `w` and `h` are cell spans. A linked bin uses
its printed `MPB:` key as its workspace location ID. Existing or archived IDs
block installation. The transaction never moves inventory or binds hardware.

Workspace backup includes these shared Places, coordinates and inventory.
Private Studio records stay outside the shared backup.

## Local checks

Run `.venv/bin/python -m pytest tests/test_studio.py tests/test_supabase_locations.py`.
The tests use temporary SQLite databases, synthetic members and a simulated
REST transport. To check the database transaction separately, use a disposable
local PostgreSQL database with the full migration history and Supabase test roles.
Run `psql -X -v ON_ERROR_STOP=1 -f tests/studio_install.sql` against that database.
The fixture checks role changes, stale revisions, rollback across multiple batches
and retry. Its outer transaction rolls back.
