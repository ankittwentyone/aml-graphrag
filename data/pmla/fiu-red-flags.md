# FIU-IND RF-01 Structuring

Red flag RF-01 covers structuring: several payments in a short window, each just under a round threshold, split across counterparties so that no single payment crosses the reporting line. Count the payments in the band and cite each transaction id and exact amount.

# FIU-IND RF-02 Circular layering

Red flag RF-02 covers circular layering. A closed loop of three or four hops that returns to the origin within 72 hours, with timestamps moving forward, is a layering typology. Cite every hop in the loop.

# FIU-IND RF-03 Rapid pass-through

Red flag RF-03 covers rapid pass-through. Funds arrive and leave the same account within a few hours, in similar amounts, and the outbound counterparty is not the inbound counterparty. The account balance does not retain the value.

# FIU-IND RF-04 Fan-out and fan-in

Red flag RF-04 covers fan-out and fan-in. Fan-out is one account paying many counterparties in a short window with similar amounts. Fan-in is many accounts paying one account in a short window with similar amounts. Dispersion of the amounts is low relative to the mean.

# FIU-IND RF-05 Sanctions and PEP

Red flag RF-05 covers a sanctions, PEP, or UAPA watchlist match on a party to the flow. A screening timeout is not a clean result. The match identifier must be the id returned by the screening call for this investigation.
