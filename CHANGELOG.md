# Changelog

## 1.0.3 (2026-11-19)

Markers. Put the look cursor on any hex, press Shift and M, type a name, and press Enter: the hex is now marked, so the door you came in by can be called exactly that. Markers get a scanner category of their own, listed from anywhere on the level, and anything sitting on a marked hex is named with its marker, so a marked door reads as "Door, to the bar" and stands apart from all the other doors. Shift and M on a marker renames it, or removes it if you press Enter without typing anything. Markers are shared by every save and character by default; set shared to no under [markers] in access.ini to keep them per save instead.

Travel on the world map works again. Five faults, all the mod's. The mod's clicks on the world map were too quick for it: with sfall's world map speed patch the screen only looks at the mouse every 66 milliseconds or so, and a click shorter than that was never seen, so most journeys simply did not start. Clicks there are now held long enough to be noticed. Places with no row in the list on the right, the Toxic Caves among them, were travelled to by clicking the middle of their square, which is outside the place itself: you arrived beside it, in open country, with no way in. The mod now aims at the place's own point, and Enter on a place's square when you are beside it rather than in it takes you the last few steps. Places in the list were picked by pointing at their row, and when the pointer settled on the wrong row the game went nowhere; the list answers to Control with F1 to F7, so the mod now presses those instead and points at nothing. Clicking the map could say "not travelling" while you were in fact on your way, because the mod checked the click against a view the journey had already moved. And if the arrow keys had scrolled the view away from you, which they do on this screen, travelling anywhere said it could not scroll that square into view: the mod now presses Home to centre the view on you first, and can scroll across the whole map rather than six squares of it.

Clicks work again with Windows display scaling. With scaling above 100%, numpad plus and minus stopped doing anything on either map: the game's pointer moved to the right place, but Windows put the click somewhere else. The mod now works in the same screen pixels as the game, and before every click it checks the Windows pointer is over the game, saying so instead of clicking if it is not.

Opening the world map no longer reads out "View east" over and over while the game slides the view across to you; the view is announced only when you scroll it yourself, with the arrow keys or Home. And a place's position in the game is the corner of its area, not its middle, so travelling to small places such as the Toxic Caves stopped just beside them; the mod now travels into the middle of the area, and you arrive at the place.

The game no longer freezes when you list exits on a random encounter map. Those maps are ringed with hundreds of exit grids, and grouping them into exits took long enough that Windows closed the game; it now takes one pass.

Explosives can be armed again. U, with dynamite or plastic explosives in your active hand, offered a list of things to use them on, and using an explosive on anything does nothing in Fallout 2, so the timer never came up and the Temple of Trials' door stayed shut. U now uses an item on something only when the game itself would ask you for a target, as clicking the item in your hand does. Anything else, explosives included, is used outright: the timer opens, and once it is set the charge is dropped at your feet. Thanks to the player who reported it.

The mod now updates itself. When it starts, it checks for a newer version and asks, in an ordinary Windows box, whether to install it. Say yes, and it downloads the update, installs it and starts again, speaking as it goes: a quarter, a half and three quarters of the way through the download and through the install, then which version you now have. Say no, and you will not be asked about that version again. Set check to no under [updates] in access.ini to stop the question. This version has to be installed by hand, as before; every version after it can arrive this way.

## 1.0.2 (2026-11-06)

The mod now supports subtitle reading. Subtitles in cutscenes are read in sink with spoken dialog as lines come up, and are saved to the mod’s log for later perusal. Thanks to zargonbr on audiogames.net for the suggestion.

## The mod's own keys can now be rebound via keys.ini, a shortcut to which has been included in the Start menu. The F1 help reflects what you’ve set your keybinds to, and should you include a key value that the mod does not recognise, it will default to... well, defaults. There was probably a less idiosyncratic way to write that.

## 1.0.1 (2026-10-24)

Previously, the mod read the game's text as though every language were English. Fallout 2 writes each translation in its own character set, with the result that languages like Russian came out as gibberish, Polish, Czech and Hungarian lost their accented letters, and accented names in other languages went missing from the character sheet and Pip-Boy. Each language is now read in its own character set. Thanks to morozx1 on audiogames.net for reporting.

When choosing somewhere on the world map to travel to, the mod would ever so politely inform you that the game hadn't taken it, even when it had. This has been fixed, and the mod no longer lies.

Travelling on the world map now plays a sound for every tile crossed, as walking does on the explore view. The cursor no longer makes a noise as you move it around the world map.

## 1.0.0 "Fat Man" (2026-10-23)

The first release for players.

