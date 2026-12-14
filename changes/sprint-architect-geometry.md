Bump: minor

The combat engine no longer imports any Architect module. Entomb chambers, Reshape and the legendary terrain actions, the Cathedral's bonus and its end, Legendary Resistance's grant, the tidewalker's crossing of the Architect's domain and the construct summon all reach the core through the encounter registry. Fights play and report as before.

The Architect, Choir and Still rules follow the owning creature row in the selected pack. No engine code names their creature ids. Each registered family requires exactly one owner, and content check, seeding and startup refuse a pack with none or two, naming the family and the rows. Scene entry follows the encounter template's creature reference, so a template id is authored independently of its owner. The fixture pack registers only the Architect and Choir, the two families it authors. Python alone validates legendary blocks: the unused TypeScript copy is gone.

The engine Measure also counts family values spelled as constant string expressions (`+`, constant f-strings, `"".join`), and the encounter import guard also scans `reaction_windows.py`.

Release steps: none.
