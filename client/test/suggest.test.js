// Autocomplete for the hunt/drill filter fields: `npm test` (node --test).
import assert from "node:assert/strict";
import { test } from "node:test";
import { prepare, suggest } from "../src/suggest.js";

const items = prepare([
  "500 겔더 쿠폰",
  "50 겔더 쿠폰",
  "1000 겔더 쿠폰",
  "메로우의 아가미",
  "카오스 드릴",
  "드릴 가이드북",
  "슈퍼 카오스 드릴",
  "귀환날개(고스트블루)",
  "귀환날개(데저트)",
  "귀환날개(까발라)",
  "귀환날개(웁스부두)",
  "귀환날개(인어궁전)",
  "귀환날개(코라비치)",
  "Mini Drill",
]);

test("shows at most five names", () => {
  assert.equal(suggest(items, "귀환").length, 5);
  assert.equal(suggest(items, "귀환", { limit: 3 }).length, 3);
});

test("ranks exact, then prefix, then contains; shorter first within a rank", () => {
  assert.deepEqual(suggest(items, "카오스 드릴"), ["카오스 드릴", "슈퍼 카오스 드릴"]);
  assert.deepEqual(suggest(items, "드릴"), ["드릴 가이드북", "카오스 드릴", "슈퍼 카오스 드릴"]);
  assert.deepEqual(suggest(items, "겔더 쿠폰"), ["50 겔더 쿠폰", "500 겔더 쿠폰", "1000 겔더 쿠폰"]);
});

test("ignores spaces and case like the game names it completes", () => {
  assert.deepEqual(suggest(items, "500겔더"), ["500 겔더 쿠폰"]);
  assert.deepEqual(suggest(items, "mini d"), ["Mini Drill"]);
});

test("leaves out names already in the list and blank queries", () => {
  assert.deepEqual(suggest(items, "카오스", { exclude: ["카오스 드릴"] }), ["슈퍼 카오스 드릴"]);
  assert.deepEqual(suggest(items, "  "), []);
  assert.deepEqual(suggest(null, "드릴"), []);
});

test("an exact match that is already typed still shows (Tab keeps it)", () => {
  assert.equal(suggest(items, "메로우의 아가미")[0], "메로우의 아가미");
});

test("duplicate names appear once", () => {
  assert.deepEqual(suggest(prepare(["코라퓨퓨", "코라퓨퓨", "코라 퓨퓨"]), "코라"), ["코라퓨퓨", "코라 퓨퓨"]);
});
