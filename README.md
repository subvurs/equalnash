# Equal Nashville

**[equalnashville.com](https://equalnashville.com)**

A calendar of gatherings, rallies, workshops and mutual-aid events across
Nashville, collected from what local community organizations already announce
publicly on Instagram and put in one place, with links back to the organizers.

This repository builds that site.

## How it works

Once a day we read the public posts of the organizations listed under
[sources](https://equalnashville.com/sources.html). A post that announces a
dated, public event becomes a listing. Several organizations often announce the
same gathering, so those are combined into one entry that credits each of them.

Twice a week the same listings go out on
[@equalnash](https://www.instagram.com/equalnash/) as a post, or as several when
one will not hold them, crediting each organizer by name. You can see the next
one before it is posted, on the
[next post](https://equalnashville.com/preview.html) page.

## Taking the calendar with you

Every event page has an add-to-calendar link and its own `.ics` file. The whole
calendar is a feed at `/events.ics`; each organization has a page
(`/org/<handle>.html`) and a feed of its own, and so does each category
(`/category/<slug>.html`). Upcoming events are also published as plain data at
`/events.json`, with the same credits and the same caveats, for anyone who
would rather build on the calendar than scrape it.

## What this is not

We are not the organizer of any event listed here, and a listing is not an
endorsement. Details change, and the post we read may be out of date by the
time you read the page. Confirm with the organizer before you travel.

## Adding your event

Post your public Nashville event on Instagram and tag it **#equalnashville**.
We will see it on the next daily run.

That is a review, not a guarantee. A person reads every submission, and some
will not be listed: no specific date, not open to the public, or outside
Nashville. We would rather say so plainly than promise a listing we cannot
always give.

Your account has to be a public Instagram professional account for the search
to reach it.

## Who we read

The organizations whose posts this calendar is built from are listed at
[sources](https://equalnashville.com/sources.html). If one is missing, say so
on [@equalnash](https://www.instagram.com/equalnash/).

## Corrections

If a listing is wrong, or your organization would rather not be included, the
fastest fix is to say so on
[@equalnash](https://www.instagram.com/equalnash/) and we will correct or
remove it.

## Privacy

The site has no analytics, no cookies and no trackers, and loads no fonts,
scripts or images from anyone else. Nobody is told that you visited.

## About the code

Python, no framework and no database server: a static site generator and a
daily job. Everything published comes from public posts, and every listing
links back to the post it came from.

This repository is public because the site is served from it. It is not a
product looking for contributors and there is no support channel here. For
anything to do with a listing, use
[@equalnash](https://www.instagram.com/equalnash/).
