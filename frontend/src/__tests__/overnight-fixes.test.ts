import { describe, expect, it } from "vitest";
import { pesewasFromGhs } from "../lib/pricing";
describe("pesewasFromGhs strict parsing", () => {
  it.each([["150",15000],["1,250.50",125050],["0.01",1]])("%s -> %i",(v,e)=>expect(pesewasFromGhs(v)).toBe(e));
  it.each(["-500","12a34","1.2.3","","abc","1.234"])("rejects %s",(v)=>expect(pesewasFromGhs(v)).toBe(0));
});
