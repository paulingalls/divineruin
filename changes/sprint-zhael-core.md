Bump: minor

No gameplay change. Zhael's Fate's Thread, Lucky, Unravel Fate and Foretold Words behave as before. Under the hood, each now decides on plain data in a pure core: who may take a reroll offer, whether a round may be rewound and what the rewind restores, and what a forecast binds. The database and voice layers load facts, call the core and save the result. The Fate tests now share one party setup, and duplicate rows are gone. Zhael's test-to-code ratio fell from 10.12 to 7.45, and its mock and private-import count fell from 46 to 41. Unravel Fate's rewind also restores stolen-item marks correctly.

Release steps: none.
