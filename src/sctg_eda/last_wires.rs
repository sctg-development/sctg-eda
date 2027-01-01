// Copyright (c) 2026 SCTG Development - Ronan Le Meillat
// SPDX-License-Identifier: MIT
//! Draws the last wires of the board: `last_wires.py` starts it, after the router has given up on them.
//!
//! The router moves the neighbours of an open wire more or less by chance, and turns in circles when the board is dense.  Here a wire may
//! pass over the others, at a price.  The cheapest way then names the few wires that really are in its way; they are removed and drawn again
//! by the same rule.  Each quarrel makes the disputed place more expensive for everybody, so that in the end one of the two goes round it.
//! This is the method of McMurchie and Ebeling, "PathFinder", 1995.
//!
//! Only two layers, the outer ones: the planes stay whole.  The rule check of KiCad is the judge of the result, not this program.
//!
//! Input, one item for each line, in mm, the words separated by tabs:  `size <width> <height>`,
//! `wire <step of the grid> <width of a track> <width of a via> <its hole> <between two holes> <detour worth a via> <distance>`,  `limit <number of wires to try>`,
//! `item <net> <kind> <layers> <distance> <half width> <x y>...` with the kind `pad`, `fixed`, `loose`, `forbidden`, and the layers as a sum:
//! 1 front, 2 rear, 4 any inner one.  One point or two are a round or a track, more are a polygon.  `hole <x> <y> <radius>`.  `open <net>`.
//! `explain`: draws nothing, and says what closes the way of each open net, as if the loose copper were not there.
//! Output:  `net <net>` for each net drawn again, then its `track <layer> <x y> <x y>` and `via <x> <y>`.  Exit code 1: some wires are missing.
//! Output of `explain`:  `closed <net> <layer, or 2 for a via> <x y>` for each place where fixed copper would have to move.
use std::cmp::Reverse;
use std::collections::{BTreeSet, BinaryHeap, HashMap, VecDeque};
use std::io::Read;

/// Sizes of the new wires, from the line `wire` [mm].
#[derive(Clone, Copy)]
struct Wire {
    /// Step of the grid.  The pins of a fine processor are 0.4 mm apart: with a step of 0.2 mm half of the possible ways would be lost.
    step: f64,
    /// Half of a track, half of a via, half of its hole.
    track: f64,
    via: f64,
    hole: f64,
    /// Distance between two holes: below it the drill of the manufacturer may break the wall between them.
    between: f64,
    /// Price of a via: ten for each step of the detour that costs the same.
    via_price: u32,
    /// Distance that the new copper asks to the others, whatever its net.
    distance: f64,
}

/// Owner of a cell that nobody may use, or that two nets forbid to each other.
const NOBODY: u16 = u16::MAX;

type Point = (f64, f64);

/// A piece of copper or a forbidden area.
///
/// One structure for all of them: a pad, a track, a via and the edge of the board differ only by their points and by their half width.
struct Item {
    /// Number of the net in the list of names; [`NOBODY`] for an area that belongs to no net.
    net: u16,
    /// Sum of the layers, as in the input: 1 front, 2 rear, 4 any inner one.
    layers: u8,
    /// Distance that the class of the net asks to all the others [mm]: 2.5 for the mains, for example.
    distance: f64,
    /// Half of the width of a track or of a via [mm]; 0 for a polygon, whose points already are its edge.
    half: f64,
    /// One point for a round, two for a track, more for a polygon.
    points: Vec<Point>,
}

/// Distance from a point to a segment.  The two ends may be the same point: this is how a round is stored.
fn to_segment(p: Point, a: Point, b: Point) -> f64 {
    let (dx, dy) = (b.0 - a.0, b.1 - a.1);
    let long = dx * dx + dy * dy;
    // Share of the way from `a` to `b` where the point is the nearest; outside 0 to 1 the nearest place is an end.
    let k = if long == 0.0 { 0.0 } else { (((p.0 - a.0) * dx + (p.1 - a.1) * dy) / long).clamp(0.0, 1.0) };
    (a.0 + k * dx - p.0).hypot(a.1 + k * dy - p.1)
}

impl Item {
    /// Distance from a point to the copper; 0 or less inside.
    fn far(&self, p: Point) -> f64 {
        let n = self.points.len();
        if n < 3 {
            return to_segment(p, self.points[0], self.points[n - 1]) - self.half;
        }
        let (mut near, mut inside) = (f64::MAX, false);
        for i in 0..n {
            let (a, b) = (self.points[i], self.points[(i + 1) % n]);
            near = near.min(to_segment(p, a, b));
            // A line to the right crosses the outline an odd number of times when it starts inside.
            if (a.1 > p.1) != (b.1 > p.1) && p.0 < (b.0 - a.0) * (p.1 - a.1) / (b.1 - a.1) + a.0 {
                inside = !inside;
            }
        }
        if inside {
            -near
        } else {
            near - self.half
        }
    }

    /// True when the two pieces touch on a layer: they are then one end for the wire, not two.
    fn touches(&self, other: &Item) -> bool {
        // Only the ends of a track count: this is also how KiCad decides, and a track drawn by rule always ends on what it joins.
        self.layers & other.layers != 0
            && (self.points.iter().any(|&p| other.points.len() > 0 && other.far(p) < -0.01)
                || other.points.iter().any(|&p| self.far(p) < -0.01))
    }
}

/// A wire of a net: its cells one after the other, each with its layer (0 front, 1 rear).
type Way = Vec<(usize, usize)>;

/// Cells that a net forbids to the others: to the middle of a track on each layer, then to the middle of a via.
///
/// It is kept, and not worked out again, because the same cells must be taken away exactly when the net is removed.
#[derive(Default)]
struct Shadow {
    track: Vec<u32>,
    via: Vec<u32>,
}

/// The grid.  Each table has one value for each cell; those of the tracks have the front first, then the rear.
///
/// Fixed copper forbids a cell, loose copper only makes it expensive.  This difference is the whole method: a wire may cross what can move.
struct Board {
    /// Sizes of the new wires.
    wire: Wire,
    /// Price to cross fixed copper, 0 when it cannot be crossed: only `explain` does it, to learn where the wall is.
    wall: u32,
    /// Number of columns and of rows.
    wide: usize,
    high: usize,
    /// For the middle of a track, two layers: the net whose fixed copper is too near, 0 for none.
    track: Vec<u16>,
    /// The same for the middle of a via, which crosses all the layers.
    via: Vec<u16>,
    /// How many movable nets are too near, now, and what the cell has cost in the past.
    busy: Vec<u16>,
    /// The same count for the middle of a via.
    busy_via: Vec<u16>,
    /// Memory of the quarrels.  It never goes down: without it two nets would throw each other out for ever.
    past: Vec<u32>,
}

impl Board {
    /// Middle of a cell on the board [mm].
    fn place(&self, cell: usize) -> Point {
        ((cell % self.wide) as f64 * self.wire.step, (cell / self.wide) as f64 * self.wire.step)
    }

    /// Cells nearer than `reach` to the copper of the item.  Only the cells of the box around it are measured: the board has two million.
    fn around(&self, item: &Item, reach: f64) -> Vec<usize> {
        // `far` counts from the copper, the box below from the points: hence the half width.
        let edge = reach + item.half;
        let range = |values: &mut dyn Iterator<Item = f64>, last: usize| {
            let (low, high) = values.fold((f64::MAX, f64::MIN), |(l, h), v| (l.min(v), h.max(v)));
            let first = ((low - edge) / self.wire.step).floor().max(0.0) as usize;
            first..((((high + edge) / self.wire.step).ceil().max(-1.0) + 1.0) as usize).min(last)
        };
        let (columns, rows) =
            (range(&mut item.points.iter().map(|p| p.0), self.wide), range(&mut item.points.iter().map(|p| p.1), self.high));
        // The small amount: a distance that is exactly the rule is allowed.
        rows.flat_map(|y| columns.clone().map(move |x| y * self.wide + x)).filter(|&c| item.far(self.place(c)) < reach - 1e-6).collect()
    }

    /// Writes the owner of a cell that may have one already.  Two nets that both forbid it to the others leave it to nobody.
    fn claim(owner: &mut u16, net: u16) {
        *owner = if *owner == 0 || *owner == net { net } else { NOBODY };
    }

    /// Forbids to the other nets the neighbourhood of a piece of copper that does not move.
    ///
    /// The half width of the future track is added here, once: the search then only looks at the middle of the track, a single cell.
    fn fix(&mut self, item: &Item, kind: &str) {
        for layer in 0..2 {
            if item.layers & (1 << layer) != 0 {
                for cell in self.around(item, item.distance + self.wire.track) {
                    Self::claim(&mut self.track[layer * self.wide * self.high + cell], item.net);
                }
            }
        }
        for cell in self.around(item, item.distance + self.wire.via) {
            Self::claim(&mut self.via[cell], item.net);
        }
        if kind == "pad" {
            // Not even its own net may put a via there: the solder would flow into the hole.
            for cell in self.around(item, self.wire.via + 0.1) {
                self.via[cell] = NOBODY;
            }
        }
    }

    /// What the loose copper of a net forbids to the other nets.
    fn shadow(&self, items: &[Item]) -> Shadow {
        // Sets: two pieces of the same net overlap at each corner, and a cell must be counted once for each net.
        let (mut track, mut via) = (BTreeSet::new(), BTreeSet::new());
        for item in items {
            for layer in 0..2 {
                if item.layers & (1 << layer) != 0 {
                    track.extend(self.around(item, item.distance + self.wire.track).iter().map(|c| (layer * self.wide * self.high + c) as u32));
                }
            }
            via.extend(self.around(item, item.distance + self.wire.via).iter().map(|&c| c as u32));
        }
        Shadow { track: track.into_iter().collect(), via: via.into_iter().collect() }
    }

    /// Adds a net to the count of the cells, or takes it away.
    fn count(&mut self, shadow: &Shadow, add: bool) {
        let change = |n: &mut u16| *n = if add { *n + 1 } else { *n - 1 };
        // The two tables always change together: a cell counted on one side only would stay expensive for ever.
        shadow.track.iter().for_each(|&c| change(&mut self.busy[c as usize]));
        shadow.via.iter().for_each(|&c| change(&mut self.busy_via[c as usize]));
    }

    /// Cheapest way from any `start` to any `goal`, over the loose copper of the others at the price `quarrel`.
    ///
    /// Algorithm of Dijkstra.  `vias` are the ones that the net has already: their holes must stay apart from the new ones.  `None` when fixed
    /// copper closes every way.
    fn search(&self, net: u16, start: &[usize], goal: &[bool], vias: &[usize], quarrel: u32) -> Option<Way> {
        // A place is one number: cells of the front first, then those of the rear. It is shorter to store and to compare than a pair.
        let plane = self.wide * self.high;
        let (mut price, mut before) = (vec![u32::MAX; 2 * plane], vec![u32::MAX; 2 * plane]);
        // `Reverse`: the heap of Rust gives the largest value first, and the cheapest one is wanted.
        let mut waiting = BinaryHeap::new();
        for &s in start {
            price[s] = 0;
            waiting.push(Reverse((0u32, s)));
        }
        while let Some(Reverse((cost, at))) = waiting.pop() {
            // A cheaper way to this cell was found after this line entered the queue.
            if cost > price[at] {
                continue;
            }
            if goal[at] {
                // Walk back to the start, then turn the list round.
                let (mut way, mut here) = (vec![(at / plane, at % plane)], at);
                while before[here] != u32::MAX {
                    here = before[here] as usize;
                    way.push((here / plane, here % plane));
                }
                way.reverse();
                return Some(way);
            }
            let (layer, cell) = (at / plane, at % plane);
            let (x, y) = ((cell % self.wide) as isize, (cell / self.wide) as isize);
            let mut go = |to: usize, step: u32, others: u32| {
                let sum = cost + step + others * quarrel + self.past[to];
                if sum < price[to] {
                    price[to] = sum;
                    before[to] = at as u32;
                    waiting.push(Reverse((sum, to)));
                }
            };
            // The eight neighbours on the same layer, then the same cell on the other layer.
            for (dx, dy) in [(1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)] {
                let (u, v) = (x + dx, y + dy);
                if u < 0 || v < 0 || u >= self.wide as isize || v >= self.high as isize {
                    continue;
                }
                let to = layer * plane + v as usize * self.wide + u as usize;
                let open = self.track[to] == 0 || self.track[to] == net;
                if open || self.wall > 0 {
                    // 14 for 10: a step at 45 degrees is longer by the square root of two.
                    go(to, if dx != 0 && dy != 0 { 14 } else { 10 } + if open { 0 } else { self.wall }, self.busy[to] as u32);
                }
            }
            let free = self.via[cell] == 0 || self.via[cell] == net;
            let apart = |&v: &usize| {
                let (a, b) = (self.place(v), self.place(cell));
                (a.0 - b.0).hypot(a.1 - b.1) > 2.0 * self.wire.hole + self.wire.between
            };
            if (free || self.wall > 0) && vias.iter().all(apart) {
                // Four times the price of a track: a via stands in the way on both layers and is wider.  A via in a wall costs more than some
                // cells of track in it, or the search would jump over each wall by two vias.
                go((1 - layer) * plane + cell, self.wire.via_price + if free { 0 } else { 8 * self.wall }, self.busy_via[cell] as u32 * 4);
            }
        }
        None
    }
}

/// Everything about one net that may be drawn again.
#[derive(Default)]
struct Net {
    /// Pads and fixed tracks, in groups that touch already.
    ends: Vec<Item>,
    /// Copper of the router, that this program may remove.
    loose: Vec<Item>,
    /// What the net forbids now, with its old copper or its new one; empty while it waits to be drawn.
    shadow: Shadow,
    /// Set once this program has drawn the net.
    ways: Option<Vec<Way>>,
}

/// Straight pieces of a way: (layer, start, end).  A via lies where the layer changes.
fn pieces(way: &Way) -> (Vec<(usize, usize, usize)>, Vec<usize>) {
    // `from`: cell where the current straight piece began.
    let (mut tracks, mut vias, mut from) = (vec![], vec![], 0);
    // Difference between two cells that follow each other: it changes when the way turns, and only then.
    let turn = |i: usize| way[i + 1].1 as isize - way[i].1 as isize;
    for i in 1..way.len() {
        let last = i + 1 == way.len();
        if way[i].0 != way[i - 1].0 {
            vias.push(way[i].1);
            from = i;
        } else if last || way[i + 1].0 != way[i].0 || turn(i) != turn(i - 1) {
            tracks.push((way[i].0, way[from].1, way[i].1));
            from = i;
        }
    }
    (tracks, vias)
}

/// Joins all the ends of a net.  Returns its ways, or `None` when fixed copper closes every one of them.
///
/// A net of more than two ends grows like a tree: each new way joins the nearest end that is still alone to anything joined before.
fn draw(board: &Board, id: u16, net: &Net, quarrel: u32) -> Option<Vec<Way>> {
    let plane = board.wide * board.high;
    // Pieces that touch are one end.  Each one begins alone, in a group of its own number; two that touch take the same number.
    // This looks at every pair: a net has some tens of pieces, so nothing better is needed.
    let mut group: Vec<usize> = (0..net.ends.len()).collect();
    for i in 0..net.ends.len() {
        for j in 0..i {
            if group[i] != group[j] && net.ends[i].touches(&net.ends[j]) {
                let (old, new) = (group[i], group[j]);
                group.iter_mut().filter(|g| **g == old).for_each(|g| *g = new);
            }
        }
    }
    // Cells that lie on the copper of one end: a way may leave or arrive at any of them.
    let cells = |which: usize| -> Vec<usize> {
        let mut found = vec![];
        for (item, _) in net.ends.iter().zip(&group).filter(|(_, g)| **g == which) {
            for layer in (0..2).filter(|l| item.layers & (1 << l) != 0) {
                // Well inside the copper, so that KiCad sees the joint.  For a track or a via, near its middle: half a diagonal of a cell, or a via
                // placed between two cells would have none, and its net would look closed.
                let deep = if item.points.len() < 3 { 0.71 * board.wire.step - item.half } else { -0.05 };
                found.extend(board.around(item, 0.0).into_iter().filter(|&c| item.far(board.place(c)) < deep).map(|c| layer * plane + c));
            }
        }
        found
    };
    // One number for each end that is really apart from the others.
    let mut names: Vec<usize> = group.clone();
    names.sort();
    names.dedup();
    let mut start = cells(names[0]);
    let mut left: Vec<(usize, Vec<usize>)> = names[1..].iter().map(|&g| (g, cells(g))).collect();
    let (mut ways, mut vias) = (vec![], vec![]);
    while !left.is_empty() {
        let mut goal = vec![false; 2 * plane];
        left.iter().flat_map(|(_, c)| c).for_each(|&c| goal[c] = true);
        let way = board.search(id, &start, &goal, &vias, quarrel)?;
        // The search stops at the first goal reached, whichever it is: only its last cell tells which end that was.
        let end = way[way.len() - 1];
        let reached = left.iter().position(|(_, c)| c.contains(&(end.0 * plane + end.1))).expect("the goal is one of the ends");
        // The next wire may leave from anywhere on what is joined already.
        start.extend(left.remove(reached).1);
        start.extend(way.iter().map(|&(l, c)| l * plane + c));
        vias.extend(pieces(&way).1);
        ways.push(way);
    }
    Some(ways)
}

/// Copper of the ways of a net, in the same form as the copper read from the board, so that both cast their shadow by the same code.
fn copper(board: &Board, id: u16, ways: &[Way]) -> Vec<Item> {
    let (mut items, distance) = (vec![], board.wire.distance);
    for way in ways {
        let (tracks, vias) = pieces(way);
        for (layer, a, b) in tracks {
            items.push(Item { net: id, layers: 1 << layer, distance, half: board.wire.track, points: vec![board.place(a), board.place(b)] });
        }
        for v in vias {
            items.push(Item { net: id, layers: 7, distance, half: board.wire.via, points: vec![board.place(v)] });
        }
    }
    items
}

/// Prints the places where fixed copper closes the only ways of a net; nothing when it has a free way.
fn explain(board: &mut Board, id: u16, name: &str, net: &Net) {
    // The loose copper can move: it is left out, by a price of zero.
    if draw(board, id, net, 0).is_some() {
        return;
    }
    // Ten millimetres of detour for each cell of wall: the thinnest wall wins, and among equal ones the shortest way.
    board.wall = (100.0 / board.wire.step) as u32;
    let plane = board.wide * board.high;
    for way in draw(board, id, net, 0).unwrap_or_default() {
        // One line for each wall, at the place where the way enters it.
        let mut inside = false;
        for (i, &(layer, cell)) in way.iter().enumerate() {
            let closed = |owner: u16| owner != 0 && owner != id;
            let (x, y) = board.place(cell);
            if i > 0 && way[i - 1].0 != layer && closed(board.via[cell]) {
                println!("closed\t{name}\t2\t{x:.3}\t{y:.3}");
            }
            let wall = closed(board.track[layer * plane + cell]);
            if wall && !inside {
                println!("closed\t{name}\t{layer}\t{x:.3}\t{y:.3}");
            }
            inside = wall;
        }
    }
    board.wall = 0;
}

/// Reads the board, draws the open nets and those that they push away, until the queue is empty or the limit is reached, then writes the answer.
fn main() {
    let mut text = String::new();
    std::io::stdin().read_to_string(&mut text).expect("the list of the copper");
    let (mut names, mut nets): (Vec<String>, HashMap<u16, Net>) = (vec![String::new()], HashMap::new());
    // The size comes first, but the compiler cannot know it: the grid is empty until then.
    let (mut board, mut queue, mut limit, mut only_explain) = (None, VecDeque::new(), 1000, false);
    // Written by the first line, before the size: the number of cells depends on the step.
    let mut wire = None;
    for line in text.lines() {
        let words: Vec<&str> = line.split('\t').collect();
        let number = |i: usize| words[i].parse::<f64>().expect("a number");
        // Numbers instead of names: they are compared some million times.  0 stays free and means "no owner".
        let mut id = |name: &str| match names.iter().position(|n| n == name) {
            Some(i) => i as u16,
            None => {
                names.push(name.into());
                names.len() as u16 - 1
            }
        };
        match words[0] {
            "size" => {
                let wire: Wire = wire.expect("`wire` comes first");
                let (wide, high) = ((number(1) / wire.step) as usize + 1, (number(2) / wire.step) as usize + 1);
                let n = wide * high;
                board = Some(Board {
                    wire,
                    wall: 0,
                    wide,
                    high,
                    track: vec![0; 2 * n],
                    via: vec![0; n],
                    busy: vec![0; 2 * n],
                    busy_via: vec![0; n],
                    past: vec![0; 2 * n],
                });
            }
            "explain" => only_explain = true,
            "limit" => limit = number(1) as usize,
            "wire" => {
                wire = Some(Wire {
                    step: number(1),
                    track: number(2) / 2.0,
                    via: number(3) / 2.0,
                    hole: number(4) / 2.0,
                    between: number(5),
                    via_price: (number(6) / number(1) * 10.0).round() as u32,
                    distance: number(7),
                })
            }
            "open" => queue.push_back(id(words[1])),
            // Kept apart from the copper: a hole matters for the vias only, and for all the nets.
            "hole" => {
                let board = board.as_mut().expect("`size` comes first");
                let hole = Item { net: NOBODY, layers: 7, distance: 0.0, half: number(3), points: vec![(number(1), number(2))] };
                // For every net, its own included: this limit protects the drill, not the insulation.
                for cell in board.around(&hole, board.wire.between + board.wire.hole) {
                    board.via[cell] = NOBODY;
                }
            }
            _ => {
                let board = board.as_mut().expect("`size` comes first");
                let kind = words[2];
                let net = if kind == "forbidden" { NOBODY } else { id(words[1]) };
                let points = (6..words.len()).step_by(2).map(|i| (number(i), number(i + 1))).collect();
                let item = Item { net, layers: number(3) as u8, distance: number(4), half: number(5), points };
                // A forbidden area has no net: it closes its cells but is not an end that a wire could want to reach.
                if kind == "loose" {
                    nets.entry(net).or_default().loose.push(item);
                } else {
                    board.fix(&item, kind);
                    if kind != "forbidden" {
                        nets.entry(net).or_default().ends.push(item);
                    }
                }
            }
        }
    }
    // From here the fixed part of the grid never changes again.
    let mut board = board.expect("`size`");
    // The copper of the router goes on the grid as loose copper: it stays where it is as long as nobody needs its place.
    for net in nets.values_mut() {
        net.shadow = board.shadow(&net.loose);
        board.count(&net.shadow, true);
    }
    if only_explain {
        for id in queue {
            explain(&mut board, id, &names[id as usize], nets.get(&id).expect("an open net has two ends"));
        }
        return;
    }
    // Each turn draws one net completely. The nets that it disturbs go to the end of the queue, not to its head: the others get their chance first.
    let (mut tries, mut lost) = (0, vec![]);
    while let Some(id) = queue.pop_front() {
        tries += 1;
        // Two nets may want the same single passage: no price can solve this, so the number of trials is limited.
        if tries > limit {
            lost.push(id);
            continue;
        }
        // Out of the map while it is drawn: a net must not find itself among its neighbours.
        let mut net = nets.remove(&id).expect("an open net has two ends");
        board.count(&net.shadow, false);
        // The price of a quarrel grows: at first the short way and the removal of a neighbour, later the peace.
        let quarrel = 60 + 2 * tries as u32;
        let Some(ways) = draw(&board, id, &net, quarrel) else {
            eprintln!("no way at all: {}", names[id as usize]);
            net.shadow = Shadow::default();
            nets.insert(id, net);
            lost.push(id);
            continue;
        };
        // The nets under the new way, and the disputed cells.  A shadow already holds the distances: one common cell is a fault.
        let plane = board.wide * board.high;
        // One mark for each cell of the new ways: looking for a cell in the ways themselves would be too slow.
        let (mut on, mut on_via) = (vec![false; 2 * plane], vec![false; plane]);
        for way in &ways {
            way.iter().for_each(|&(l, c)| on[l * plane + c] = true);
            pieces(way).1.iter().for_each(|&c| on_via[c] = true);
        }
        let mut hit: Vec<u16> = nets
            .iter()
            .filter(|(_, n)| n.shadow.track.iter().any(|&c| on[c as usize]) || n.shadow.via.iter().any(|&c| on_via[c as usize]))
            .map(|(&i, _)| i)
            .collect();
        // The order of a map changes at each start; the same board must always give the same wires.
        hit.sort();
        for c in (0..2 * plane).filter(|&c| on[c] && board.busy[c] > 0) {
            // A step and a half of detour, for ever, each time that the cell is disputed.
            board.past[c] += 15;
        }
        for &other in &hit {
            let one = nets.get_mut(&other).expect("just found");
            let shadow = std::mem::take(&mut one.shadow);
            board.count(&shadow, false);
            // The neighbour loses all its copper and waits for its turn; it will see the new wire as an obstacle with a price.
            if !queue.contains(&other) {
                queue.push_back(other);
            }
        }
        // From now on the new copper is loose copper like the rest: a later net may push it away in its turn.
        net.shadow = board.shadow(&copper(&board, id, &ways));
        board.count(&net.shadow, true);
        net.ways = Some(ways);
        nets.insert(id, net);
        // On the error output: the standard one is the answer and must hold nothing else.
        if tries % 25 == 0 {
            eprintln!("{tries} wires drawn, {} waiting", queue.len());
        }
    }
    // Only the nets drawn here: the Python half leaves all the others as they are.  Sorted, for the same reason as above.
    let mut done: Vec<(&u16, &Net)> = nets.iter().filter(|(i, n)| n.ways.is_some() && !lost.contains(i)).collect();
    done.sort_by_key(|(i, _)| **i);
    for (id, net) in done {
        // The name first: the Python half gives this net to everything that follows, until the next name.
        println!("net\t{}", names[*id as usize]);
        for way in net.ways.as_ref().expect("filtered") {
            let (tracks, vias) = pieces(way);
            for (layer, a, b) in tracks {
                let (a, b) = (board.place(a), board.place(b));
                println!("track\t{layer}\t{:.3}\t{:.3}\t{:.3}\t{:.3}", a.0, a.1, b.0, b.1);
            }
            // A via needs no layer: it crosses the whole board.
            for v in vias {
                println!("via\t{:.3}\t{:.3}", board.place(v).0, board.place(v).1);
            }
        }
    }
    // A net without way loses its loose copper: pushed away, it lies under the new wires, and each contact would be a fault.
    lost.sort();
    lost.dedup();
    lost.iter().for_each(|&i| println!("net\t{}", names[i as usize]));
    eprintln!("{tries} wires drawn; missing: {:?}", lost.iter().map(|&i| &names[i as usize]).collect::<Vec<_>>());
    // The code says it to the caller, which must not install a board with a missing wire.
    std::process::exit(if lost.is_empty() { 0 } else { 1 });
}
