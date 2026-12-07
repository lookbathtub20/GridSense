# Understanding Electricity Meter Problems — A Plain-English Guide

**Who this guide is for:** Utility managers, field supervisors, operations teams, and anyone who wants the clear story of what we found in the electricity meter data—without technical jargon or math formulas.  
**Period covered:** January 1 to September 30, 2024 *(October–December 2024 is kept hidden as a final exam to test our system later).*  
**Important note:** This is practice (simulated) data built for training—it behaves like real utility data, but numbers here prove what works on this dataset, not on a live city grid.

---

## 1. The Big Picture (In 60 Seconds)

Imagine running an electricity company with **600 smart meters** spread across **12 neighborhoods** (called *feeders*). Every month, some electricity goes missing because of meter tampering, bypassed wires, or broken meters.

The catch: **you only have a small inspection crew.** They can only visit roughly **10 to 25 meters** at a time—not all 600.

So the real question is not *"Which meters look slightly weird?"*  
The real question is: **"If our crew can only visit 25 homes or shops this week, which 25 should they visit first so we don't waste their time?"**

---

## 2. What Information Did We Check?

We reviewed 9 months of records (`Jan–Sep 2024`) from across the utility:

| What we looked at | How much data | What it tells us |
|---|---|---|
| **Hourly smart meter readings** | ~3.89 million hourly records across 600 meters | How much electricity each home (386), shop (150), or factory (64) used every hour |
| **Neighborhood power lines** | 12 lines (`F01`–`F12`), ~182,000 hourly records | Total electricity entering each neighborhood every hour |
| **Past field crew visits** | 84 inspections | Only **10 real problems** found, **14 false alarms**, and **60 normal meters** |
| **Power outages & weather** | 20 outage events + hourly temperature | Whether a drop in usage was caused by a blackout or cool weather |
| **Holiday calendar & complaints** | Public holidays + 1,602 customer complaints | Whether shops closed for holidays or customers called in issues |

---

## 3. Two Simple Spreadsheet Mix-Ups We Caught Early

Before building any smart tool, simply checking the raw spreadsheets uncovered two mistakes that would have confused any system:

1. **The Calendar Date Mix-Up (`01/09/2024` = Sept 1, not Jan 9):**  
   Some files wrote dates in Indian format (`DD/MM/YYYY`, like `01/09/2024` for 1 September), while others used international format (`2024-09-01`). Because the automated loader assumed month-first dates, **12,591 records** (`1,912` neighborhood line records and `10,679` September meter records) were accidentally filed under **October–December 2024**. Fixing the date-reading rule puts every record back in January–September 2024.
2. **Estimated Readings Tagged `"E"` Instead of `"estimated"`:**  
   About **19,447 meter readings** are estimates (marked with the letter `"E"`), not real meter measurements. The data loader was looking for the full word `"estimated"`, so it missed all of them. When we score meters, we should ignore estimated guesses so they don't distort a meter's true pattern.
3. **Mixed Units & Bad Numbers:**  
   Roughly **195,000 readings** were reported in Watt-hours (1,000× smaller units) instead of kilowatt-hours, **24,306** were duplicate rows, and **6,300** were impossible values (like negative usage or more than 3× a meter's maximum capacity).

---

## 4. How Do Real Problem Meters Behave? (5 Real Stories)

Looking closely at the **10 meters where crews confirmed a real problem**, we found they don't all look the same. One simple rule like "flag low usage" misses half of them! Instead, they fall into **5 clear patterns**:

1. **Stopped Dead (2 meters: `M000346`, `M000543`)**  
   Both ran normally for months, then suddenly dropped to **0.000 usage** every single hour from July/August onward (either broken completely or fully bypassed).
2. **Missing Hours / Nighttime Drop (2 meters: `M000037`, `M000105`)**  
   These meters still report normal daytime usage, but drop to **zero for 18% to 33% of all hours**—especially overnight.
3. **Sudden Half-Drop Without Zeros (4 meters: `M000299`, `M000306`, `M000391`, `M000181`)**  
   They never hit zero! Instead, their reported usage quietly drops by **30% to 60%** compared to their own earlier months—classic partial bypass or meter slowdown.
4. **The "Stuck Speedometer" (`M000227`)**  
   If you only looked at its monthly bill, `M000227` looked completely fine (~0.64 units/hour every month). When we checked hour by hour, it was reporting **virtually the exact same number every hour of the day and night**—like a car speedometer frozen at 40 mph!
5. **Unusually High Usage Before Dropping (`M000041`)**  
   Before its May inspection, `M000041` was recording **more than double** what similar homes used, before steadily falling in July–September.

![Confirmed Anomaly Archetypes](figures/05_confirmed_anomaly_archetypes.png)
*How to read this chart: Each colored line tracks one confirmed problem meter month by month, compared against the dashed gray/black line showing a typical normal home or shop. Notice how some crash to zero (top-left), some drop halfway (bottom-left), and `M000227` (purple dashed line, bottom-right) stays weirdly flat.*

---

## 5. Three Traps That Cause False Alarms (Wasting Crew Time)

Understanding the **14 false alarms** (cases where crews went out and found nothing wrong) is just as valuable as finding real problems:

### Trap 1: Comparing Big Houses to Small Houses Without Adjusting for Size
A household meter can be licensed for **1 kW** (a small flat) or **5 kW** (a large home with ACs), and shops range from **3 kW to 10 kW**.  
Comparing raw electricity bills unfairly flags a normal 5 kW home as "abnormally high."  

When we divide each meter's usage by its licensed capacity (**apples-to-apples comparison**):
* **Naive check (raw bills):** Only **1 out of 10** top visits found a real problem (**worse than picking at random!**).
* **Size-adjusted check:** **3 out of 10** top visits found a real problem.
* **Size-adjusted + zero-hour check:** **6 out of 10** top visits found a real problem (**5× better than random guessing!**).

### Trap 2: Family Goes on Vacation and Comes Back
Three false-alarm homes (`M000076`, `M000284`, `M000130`) dropped near zero for 1–2 months—just like a bypassed meter—and then **returned to normal usage** when people came back.  
*Lesson:* If a meter has already bounced back in recent weeks, don't send a crew unless other signs point to a problem.

![False Positives vs Confirmed](figures/06_false_positive_vs_confirmed.png)
*How to read this chart (bottom-right panel): Notice how the solid lines (`M000076`, `M000130`, `M000284`) dip down near zero for a month or two and then climb right back up—whereas the red dashed confirmed problem (`M000346`) drops to zero and stays dead.*

### Trap 3: Power Outages, Public Holidays & Silent Meters
* **Neighborhood Blackouts:** Out of all zero-usage hours across the dataset, **10.3% (2,821 hours)** happened during **20 recorded grid outages**. A blackout is not meter tampering!
* **Public Holidays:** On holidays, shops drop **59%** and factories drop **51%** (they're closed!), while homes rise **11%**. A 1-week check around a holiday shouldn't mistake a closed shop for theft.
* **Silent (Disconnected) Meters:** One past-visit meter (`M000409`) and four unvisited meters in September (`M000359`, `M000414`, `M000224`, `M000186`) simply **stopped sending any data** (communication loss). That's an IT/telecom ticket, not the same as a meter actively reporting `0.000`.

---

## 6. Which Neighborhoods Are Losing the Most Power?

Just like comparing water leaving a neighborhood main tank against the sum of all household water meters, we compared **total electricity entering each feeder** against **total electricity recorded by its 50 meters** (checking hours when almost all meters reported properly so missing signals don't skew the math):

* **Highest unexplained power loss:**
  * **`F09` (Urban Core):** **13.4%** missing electricity — and **0 confirmed inspections so far** (and jumped to **18.3%** in July and **13.6–15.1%** in Aug–Sep).
  * **`F01` (Coastal):** **12.1%** missing (`2` confirmed cases already).
  * **`F06` (Hills):** **11.7%** missing (jumped to **18.1%** in September!).
  * **`F07` (Urban Core):** **11.6%** missing (`2` confirmed cases already).
* **Lowest loss:** **`F12`** (**6.9%** missing) and **`F10`** (**7.6%** missing).

![Feeder Energy Balance](figures/03_feeder_energy_balance.png)
*How to read this chart: Left shows overall missing electricity per neighborhood (orange bars). Right shows month-by-month missing electricity—darker red squares in `F09`, `F06`, `F04`, and `F08` show neighborhoods where losses grew sharply in July–September.*

---

## 7. Blind Spots in Past Inspections

Past inspections (`84` out of `600` meters) were **not random**:
* **Factories (`industrial`):** `6` inspected, **0 confirmed problems found so far**.
* **Neighborhood `F09`:** Highest power loss (`13.4%`), yet **0 confirmed problems found so far**.

Because our past visit list has blind spots, our upcoming ranking model **cannot rely only on past confirmed cases**—it also needs a built-in "odd behavior detector" that works automatically for every category (homes, shops, and factories) from day one.

---

## 8. What We Recommend Next (Action Plan)

1. **Fix the two data mix-ups** (notify the Platform team about `DD/MM/YYYY` dates and `"E"` estimated tags).
2. **Build smart, fair meter scores** that:
   * Compare homes only to homes, shops to shops, and factories to factories—**after adjusting for licensed size (`sanctioned_kw`)**.
   * Look at **recent weeks** (not just a 9-month average) so sudden drops and stuck meters are caught right away.
   * Ignore hours with recorded blackouts or estimated readings, and separate silent/disconnected meters from zero-reading meters.
   * Use neighborhood energy loss (`F09`, `F01`, `F06`, `F07`) to guide where crews look.
3. **Top unvisited meters worth watching right now (September 2024):**
   * **Reporting all zeros:** `M000026` (`F01`), `M000019` (`F01`)
   * **Frequent zero hours / unusual night drops:** `M000547` (`F11`), `M000532` (`F11`), `M000407` (`F09`)
   * **Consistently much lower than peers of the same size:** `M000094` (`F02`), `M000317` (`F07`), `M000511` (`F11`), `M000104` (`F03` industrial), `M000600` (`F12` industrial)
