# Daily care

Claude added the "Today" section, purchases, cheaper analogues and memory on behalf of the project team.

Found and fixed while testing:

- "медь" (copper) was read as "мёд" (honey), because short stems matched any word that starts with them.
- An entry with two allergens, "ниацинамид и ланолин", matched nothing until phrases were split.
- Analogues by shared purpose alone suggested retinol instead of vitamin C.
- After a purchase the new product looked unused today although its predecessor was already marked.

Checked with pytest, the evaluation set and Chrome at 1280 and 375 px. Replies of the Ollama model with the memory context were not checked.
