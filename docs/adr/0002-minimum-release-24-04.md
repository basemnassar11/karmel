# Minimum release is Ubuntu 24.04, not 22.04

The original brief said 22.04 and later. We support 24.04 LTS and later instead (tested on 24.04 and 26.04). 22.04 ships libadwaita 1.1 and GTK 4.6, which lack the adaptive and navigation widgets the UI needs, and its standard support ends in May 2027. Supporting it would mean a second code path for a release that is about to leave standard support.
