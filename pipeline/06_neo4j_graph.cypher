// =====================================================================================
// PodPulse - Neo4j graph model, loading and graph queries
//
// Graph model (property graph built from the Silver layer; PII already masked)
//
//   (:User {user_id, plan, country, email_masked})
//        -[:LISTENED {plays, total_seconds, completed, first_listened, last_listened}]->
//   (:Episode {episode_id, title, duration_sec})
//        -[:EPISODE_OF]->
//   (:Show {show_id, title, language})
//        -[:PUBLISHED_BY]-> (:Publisher {name, country})
//        -[:IN_CATEGORY]->  (:Category {name, level, live_supply_share})
//                               -[:SUBCATEGORY_OF]-> (:Category {level:'top'})
//
//   5 node labels, 5 relationship types.
//   LISTENED aggregates the 11,820 sessions to one edge per (user, episode) pair.
//
// How to use this file
//   * Sections marked  // @load <name>  are executed by 06_neo4j_load.py with a $rows parameter
//     (UNWIND = one CREATE/MERGE per input row, sent in batches).
//   * Sections marked  // @query <id>  are run by hand in the Neo4j Aura console (Query tab).
// =====================================================================================

// @load constraints
CREATE CONSTRAINT user_id IF NOT EXISTS FOR (u:User) REQUIRE u.user_id IS UNIQUE;
CREATE CONSTRAINT episode_id IF NOT EXISTS FOR (e:Episode) REQUIRE e.episode_id IS UNIQUE;
CREATE CONSTRAINT show_id IF NOT EXISTS FOR (s:Show) REQUIRE s.show_id IS UNIQUE;
CREATE CONSTRAINT publisher_name IF NOT EXISTS FOR (p:Publisher) REQUIRE p.name IS UNIQUE;
CREATE CONSTRAINT category_name IF NOT EXISTS FOR (c:Category) REQUIRE c.name IS UNIQUE;

// @load publishers
UNWIND $rows AS r
MERGE (p:Publisher {name: r.publisher_name})
SET p.country = r.publisher_country;

// @load categories
UNWIND $rows AS r
MERGE (c:Category {name: r.category_name})
SET c.level = r.level, c.live_supply_share = r.live_supply_share;

// @load category_hierarchy
UNWIND $rows AS r
MATCH (child:Category {name: r.child}), (parent:Category {name: r.parent})
MERGE (child)-[:SUBCATEGORY_OF]->(parent);

// @load shows
UNWIND $rows AS r
MERGE (s:Show {show_id: r.show_id})
SET s.title = r.show_title, s.language = r.show_language
WITH s, r
MATCH (p:Publisher {name: r.publisher_name})
MERGE (s)-[:PUBLISHED_BY]->(p);

// @load show_categories
UNWIND $rows AS r
MATCH (s:Show {show_id: r.show_id}), (c:Category {name: r.category_name})
MERGE (s)-[:IN_CATEGORY]->(c);

// @load episodes
UNWIND $rows AS r
MERGE (e:Episode {episode_id: r.episode_id})
SET e.title = r.episode_title, e.duration_sec = r.episode_duration_sec
WITH e, r
MATCH (s:Show {show_id: r.show_id})
MERGE (e)-[:EPISODE_OF]->(s);

// @load users
UNWIND $rows AS r
MERGE (u:User {user_id: r.user_id})
SET u.plan = r.plan_name, u.country = r.user_country, u.email_masked = r.email_masked;

// @load listened
UNWIND $rows AS r
MATCH (u:User {user_id: r.user_id}), (e:Episode {episode_id: r.episode_id})
MERGE (u)-[l:LISTENED]->(e)
SET l.plays = r.plays, l.total_seconds = r.total_seconds, l.completed = r.completed,
    l.first_listened = datetime(r.first_listened), l.last_listened = datetime(r.last_listened);

// =====================================================================================
// CHECK - node and relationship counts (screenshot)
// =====================================================================================
// @query C0
MATCH (n) RETURN labels(n)[0] AS label, count(*) AS nodes ORDER BY label;
// @query C0b
MATCH ()-[r]->() RETURN type(r) AS relationship, count(*) AS edges ORDER BY relationship;

// =====================================================================================
// G1-G3 - three Cypher queries on the graph model
// =====================================================================================

// @query P3-1  Business question: What does one listener's world look like - which episodes,
//              shows and categories is user 10100 connected to?   (switch the result to Graph view)
MATCH path = (u:User {user_id: 10100})-[:LISTENED]->(:Episode)-[:EPISODE_OF]->(:Show)-[:IN_CATEGORY]->(:Category)
RETURN path
LIMIT 40;

// @query P3-2  Business question: In every top-level category, which three shows reach the most
//              distinct listeners?   (pattern match across 5 node types + aggregation)
MATCH (u:User)-[:LISTENED]->(:Episode)-[:EPISODE_OF]->(s:Show)-[:IN_CATEGORY]->(:Category)
      -[:SUBCATEGORY_OF*0..1]->(top:Category {level: 'top'})
WITH top, s, count(DISTINCT u) AS listeners
ORDER BY top.name, listeners DESC
WITH top, collect(s.title + ' (' + toString(listeners) + ')')[0..3] AS top_shows
RETURN top.name AS category, top.live_supply_share AS live_market_supply_share, top_shows
ORDER BY category;

// @query P3-3  Business question: How is user 10100 connected to a listener with whom they share
//              no episode at all? (multi-hop path finding: the shortest chain of episodes and
//              shows linking two people who never played the same episode)
MATCH (a:User {user_id: 10100})
MATCH (b:User)
WHERE b <> a AND NOT EXISTS { (a)-[:LISTENED]->(:Episode)<-[:LISTENED]-(b) }
WITH a, b ORDER BY b.user_id LIMIT 1
MATCH p = shortestPath((a)-[:LISTENED|EPISODE_OF*..8]-(b))
RETURN b.user_id AS other_user, p, length(p) AS hops;

// =====================================================================================
// Queries that play to the graph's strengths (relationship traversal)
// =====================================================================================

// @query G1  Business question: Which episodes should we recommend to user 10100? Find listeners
//            with the most episodes in common with them ("people like you"), then the episodes
//            those listeners played that user 10100 has not heard yet.
//            (collaborative filtering: User -> Episode <- User -> Episode, 3 hops)
MATCH (me:User {user_id: 10100})-[:LISTENED]->(e:Episode)<-[:LISTENED]-(peer:User)
WITH me, peer, count(DISTINCT e) AS shared_episodes
ORDER BY shared_episodes DESC
LIMIT 25
MATCH (peer)-[:LISTENED]->(rec:Episode)-[:EPISODE_OF]->(s:Show)
WHERE NOT EXISTS { (me)-[:LISTENED]->(rec) }
RETURN rec.episode_id AS episode_id, rec.title AS episode, s.title AS show,
       count(DISTINCT peer) AS similar_listeners, sum(shared_episodes) AS similarity_score
ORDER BY similar_listeners DESC, similarity_score DESC
LIMIT 10;

// @query G2  Business question: Which shows share the largest part of their audience with
//            The Curious Chronicles (show 213, our biggest show)? These are the best places to
//            cross-promote it.   (Show <- Episode <- User -> Episode -> Show, 4 hops)
MATCH (s:Show {show_id: 213})<-[:EPISODE_OF]-(:Episode)<-[:LISTENED]-(u:User)
WITH s, collect(DISTINCT u) AS audience
UNWIND audience AS u
MATCH (u)-[:LISTENED]->(:Episode)-[:EPISODE_OF]->(other:Show)
WHERE other <> s
WITH s, size(audience) AS audience_size, other, count(DISTINCT u) AS shared_listeners
RETURN other.title AS show, other.language AS language, shared_listeners,
       round(100.0 * shared_listeners / audience_size, 1) AS pct_of_curious_chronicles_audience
ORDER BY shared_listeners DESC
LIMIT 10;

// @query G3  Business question: For listeners of each top-level category, which OTHER category
//            do they also listen to most? (audience overlap between categories through the
//            category hierarchy - up to 8 hops per pair, one pattern instead of a chain of joins)
MATCH (c1:Category {level: 'top'})<-[:SUBCATEGORY_OF*0..1]-(:Category)<-[:IN_CATEGORY]-(:Show)
      <-[:EPISODE_OF]-(:Episode)<-[:LISTENED]-(u:User)
WITH c1, collect(DISTINCT u) AS listeners
UNWIND listeners AS u
MATCH (u)-[:LISTENED]->(:Episode)-[:EPISODE_OF]->(:Show)-[:IN_CATEGORY]->(:Category)
      -[:SUBCATEGORY_OF*0..1]->(c2:Category {level: 'top'})
WHERE c2 <> c1
WITH c1, size(listeners) AS c1_listeners, c2, count(DISTINCT u) AS overlap
ORDER BY c1.name, overlap DESC
WITH c1, c1_listeners, collect({category: c2.name, overlap: overlap})[0] AS best
RETURN c1.name AS category, c1_listeners AS listeners, best.category AS most_shared_category,
       best.overlap AS shared_listeners,
       round(100.0 * best.overlap / c1_listeners, 1) AS pct_overlap
ORDER BY pct_overlap DESC;
