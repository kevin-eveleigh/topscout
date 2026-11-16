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
