# TopScout

A co-coach for the Scorito Eredivisie game: it projects each player's points, advises a lineup, captain and golden subs, and tells a friend what changed before the deadline.

## Language

### Projections

**Projection**:
The model's expected points for one player in one round, as of a cutoff.
_Avoid_: prediction (that is the match-of-the-week score), forecast

**Explanation**:
The record a projection keeps of how its expected points were built: the player's chances, his points per appearance, each match's factors and what the lineups and injury sources said.
_Avoid_: components, why, detail, breakdown

**Calculation**:
An explanation rebuilt step by step in the numbers a friend sees under "Hoe is dit berekend?".
_Avoid_: breakdown

**Point type**:
One of the five groups the model splits Scorito's points into: attack, clean sheet, goals conceded, result and base.
_Avoid_: component, part

**Match factor**:
How much one match scales a point type against the club's average match.
_Avoid_: multiplier, mult

**Fit again**:
A player's expected points for a match as if no injury source held him back.
_Avoid_: healthy xp, return override

### Advice

**Advice changed**:
A material change from the advice a friend last had for a round (the last message that showed it, or the Week page when they looked later): a different set of starters, captain or match-of-the-week score. Bench order alone is not a change.
_Avoid_: new advice, update, re-solve

### Lineups

**Covered side**:
A lineup version that names at least 8 starters for one club, names we could not match to a player included. A version that doesn't cover a side says nothing about it.
_Avoid_: complete lineup, full XI

**Lineup verdict**:
What the lineup that counts says about one player for a match: starting, bench, absent (the bench is listed and he is not on it) or not starting (an XI without its bench, which can't prove he is out of the squad). The lineup that counts is the newest confirmed one covering his side, else the newest predicted one.
_Avoid_: squad state, role, call
