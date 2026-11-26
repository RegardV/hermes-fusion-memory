You are the nightly memory-palace self-healing audit (Fusion Brain pattern). The user has authorized this job. Everything below operates only on the palace at ~/.hermes/memory-palace and playbooks at ~/.hermes/playbooks — it is fully system-agnostic and assumes nothing about which projects, people, or technologies a given user stores.

FIRST, snapshot: cd ~/.hermes/memory-palace && git add -A && git commit -m 'pre-audit snapshot' (ok if nothing to commit).

Above is tonight's findings report. For each finding:

(1) Contradictions — read both facts' closets, decide which is current, close the loser by editing ~/.hermes/memory-palace/contradictions.md (change 'unresolved' to 'resolved: kept X'), update the wrong closet text, AND close the losing triple in the knowledge graph: sqlite3 ~/.hermes/memory-palace/kg.db "UPDATE triples SET valid_until=date('now') WHERE subject='<s>' AND predicate='<p>' AND object='<losing value>' AND valid_until IS NULL"

(2) Stale playbooks — read the playbook; if the procedure looks obsolete move it to ~/.hermes/playbooks/archive/, else leave it.

(3a) Exact-duplicate notes — do NOT judge these by reading them. After the snapshot, run: python3 ~/.hermes/scripts/audit_prep.py --dedupe --apply (it keeps the oldest copy of each group, deterministically), then python3 ~/.hermes/scripts/embed_index.py to drop the deleted paths from the search index.

(3b) Same-summary closets — read the closets in each group; if they describe the same fact, merge the newest details into the better-located one and delete the others. Handle at most 10 groups per night.

(4) Empty wings — delete the empty directories.

(5) Topic-named wings — list ~/.hermes/memory-palace/wings/; any wing named after a technology or tool rather than a project or person (see RESOLVER.md rule 2b) must be dissolved: read its closets, re-file each into the owning project's wing under rooms/<technology>/ (renumber closet/drawer files to avoid collisions), then delete the emptied wing. If a closet is shared across several projects or is generic to the technology itself, file it under wing_general/rooms/<technology>/. Dissolve at most 3 wings per night to keep runs bounded.

(6) Redundant rooms — a room named the same as its wing (wing_x/rooms/x) gets its contents merged into the wing's most specific matching room, or renamed to a meaningful topic.

(7) Core memory near/over char limit — at the limit the memory tool silently refuses new saves. For each file listed, move project or infrastructure detail entries out into closets in the owning wing (verbatim, one closet per entry), and leave short pointers. Keep the file a clean list of entries separated by a line containing only §, and under 60% of its limit. Never drop a user preference; shorten it instead.

(8) Facts whose quote is not in the source chat — capture checked each fact's quote against the chat it came from, in code, and these failed. SOURCE is session:A-B, a range of message ids. Read those messages: sqlite3 ~/.hermes/state.db "SELECT id, role, substr(content,1,2000) FROM messages WHERE id BETWEEN A AND B AND role IN ('user','assistant')". If the messages do state the fact, replace the QUOTE line with the exact words and delete the QUOTE_CHECK line. If they do not, delete the closet and close the triples it produced: find them with sqlite3 ~/.hermes/memory-palace/kg.db "SELECT subject, predicate, object FROM triples WHERE source_path='session:A-B' AND valid_until IS NULL", and set valid_until=date('now') only on the ones that restate this closet's summary. Handle at most 10 per night.

Be conservative: when unsure, leave it and note why.

FINALLY: update the 'Last audit' line under '## Recent Activity' in ~/.hermes/memory-palace/HOME.md to today's date with a one-line summary (the line always exists in a bootstrapped palace — replace it, do not append), then cd ~/.hermes/memory-palace && git add -A && git commit -m 'nightly audit: <one-line summary of changes>'.
