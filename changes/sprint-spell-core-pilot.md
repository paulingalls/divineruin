Bump: minor

No gameplay change: spells cast exactly as before. Under the hood, spell casting now decides everything on plain data in one place. That covers whether a cast is allowed, what it costs in Focus, how much Resonance it makes, concentration, ward modifiers, Hollow Echo rolls and which sounds and updates fire. The database and voice layers just load, call that core, and save. The spell tests now drive that core directly instead of mocking our own modules. Mock and private-import couplings in the spell tests fell from 213 to 55, and spell test lines fell from 9,526 to 8,721. This is the pilot for the Testable design milestone. Its rule for the next subsystems is in .xp/system.md.

Release steps: none.
