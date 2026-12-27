import {describe,expect,it} from "vitest";
import {bucketCounts,orderBucket,quickBookingPath,trackingStageIndex} from "../lib/customer";
describe("customer phase2",()=>{
 it("buckets orders",()=>{expect(orderBucket("SEARCHING")).toBe("pending");expect(orderBucket("EN_ROUTE")).toBe("active");expect(orderBucket("DELIVERED")).toBe("completed");expect(bucketCounts([{status:"SEARCHING"},{status:"ASSIGNED"},{status:"DELIVERED"}])).toEqual({active:1,pending:1,completed:1});});
 it("tracking stages",()=>{expect(trackingStageIndex("SEARCHING")).toBe(0);expect(trackingStageIndex("PICKED_UP")).toBe(3);expect(trackingStageIndex("DELIVERED")).toBe(5);});
 it("quick booking path",()=>{expect(quickBookingPath("Osu","Labadi","PARCEL")).toContain("/book?pickup=Osu");});
});
