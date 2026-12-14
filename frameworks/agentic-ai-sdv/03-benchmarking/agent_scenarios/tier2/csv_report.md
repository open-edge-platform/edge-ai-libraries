Work in the directory `{workspace_dir}`. It already contains `cities.csv`. Write any output files there.

`cities.csv` is a synthetic dataset of 1,000 cities with the columns `City`, `State`, `Population`, `lat` (latitude, degrees north) and `lon` (longitude, degrees east). Analyse it and write your findings as a Markdown document named `city_report.md` with one section per question:

1. **Big Texas cities** — every city in Texas with a population of at least 250,000, ordered from largest to smallest. State how many there are and their combined population.
2. **Northern cities** — every city with a latitude greater than 45.0 and a population of at least 150,000. Show each city's state, population and latitude.
3. **Florida vs. Ohio** — for each of the two states give the number of cities, the combined population, the mean and median city population, and the three largest cities.
4. **Mid-size band** — how many cities have a population between 50,000 and 90,000 (both bounds included)? List the first eight of them in alphabetical order by city name.
5. **Mountain region** — treat Arizona, Colorado, Nevada and Utah as one region. Give the number of cities, the combined population and the five largest cities in the region.

Use exact numbers computed from the file (round means to the nearest whole number) and present lists as Markdown tables.
