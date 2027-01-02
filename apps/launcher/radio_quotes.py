# MIT License
#
# Copyright (c) [2026] [Ashwin Natarajan]
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

import random
from dataclasses import dataclass
from typing import Optional, Tuple

# -------------------------------------- TYPES -------------------------------------------------------------------------

@dataclass(frozen=True)
class RadioQuote:
    """Something said on the radio. Leave out the year and the venue for a line said many times."""
    text: str
    person: str
    year: Optional[int] = None
    venue: Optional[str] = None

    @property
    def source(self) -> str:
        """Who said it, and where and when if known, e.g. "Alonso, Japan 2015"."""
        occasion = " ".join(str(part) for part in (self.venue, self.year) if part)
        return ", ".join(filter(None, (self.person, occasion)))

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

RADIO_QUOTES: Tuple[RadioQuote, ...] = (
    RadioQuote("Simply lovely", "Verstappen"),
    RadioQuote("Bono my tyres are gone", "Hamilton"),
    RadioQuote("Get in there Lewis!", "Bono"),
    RadioQuote("Have a tea break while you're at it.", "Hamilton", 2025, "Miami"),
    RadioQuote("To whom it may concern... f*** you.", "Bottas", 2019, "Australia"),
    RadioQuote("I am stupid.", "Leclerc", 2019, "Azerbaijan"),
    RadioQuote("You are great, Ross! All of you guys! We did it, we did it!", "Schumacher", 2000, "Japan"),
    RadioQuote("pizza pizza pizza", "Ricciardo", 2019, "Monza"),
    RadioQuote("holy mac 'n' cheese balls", "Ricciardo", 2020),
    RadioQuote("You can win this, George!", "Wolff", 2024, "Austria"),
    RadioQuote("Just let me f***ing drive!", "Russell", 2024, "Austria"),
    RadioQuote("All the time you have to leave the space", "Alonso", 2012, "Bahrain"),
    RadioQuote("GP2 engine! GP2! Aargh!", "Alonso", 2015, "Japan"),
    RadioQuote("What are we doing? Racing or ping pong?", "Vettel"),
    RadioQuote("There's something loose between my legs... apart from the obvious!", "Vettel", 2018, "Brazil"),
    RadioQuote("Not bad for a number two driver.", "Webber", 2010, "Britain"),
    RadioQuote("Just leave me alone, I know what to do!", "Räikkönen", 2012, "Abu Dhabi"),
    RadioQuote("I don't want, I don't want!", "Alonso", 2015, "Canada"),
    RadioQuote("Tell Esteban to defend like a lion!", "Alonso", 2021, "Qatar"),
    RadioQuote("Karma!", "Alonso", 2017, "Monza"),
    RadioQuote("Five seconds is a joke.", "Alonso", 2017, "Monza"),
    RadioQuote("OH MY LORD MAX", "Lambiase", 2021, "Abu Dhabi"),
    RadioQuote("Stop telling me useless shit!", "Piastri", 2026, "Abu Dhabi"),
    RadioQuote("Front-locking city, baby!", "Stroll", 2026, "Las Vegas"),
    RadioQuote("It is like the mushroom in Mario Kart!", "Leclerc", 2026, "Australia"),
    RadioQuote("Yeah! Good thing my underwear bottoms are black today and not white.", "Piastri", 2026, "Silverstone"),
    RadioQuote("Smooth Operator!", "Sainz", 2019, "Silverstone"),
    RadioQuote("Yabba dabba doo!", "Russell", 2024, "Austria"),
    RadioQuote("Man, I love getting taken up by my teammate. That's pretty sick.", "Lawson", 2026, "Baku"),
    RadioQuote("Can I do a donut? Is that okay - enough fuel to do that?", "Rosberg", 2016, "Abu Dhabi"),
)

# -------------------------------------- FUNCTIONS ---------------------------------------------------------------------

def pick_quote(previous: Optional[RadioQuote]) -> RadioQuote:
    """A random quote, never the previous one again."""
    return random.choice([quote for quote in RADIO_QUOTES if quote != previous])
