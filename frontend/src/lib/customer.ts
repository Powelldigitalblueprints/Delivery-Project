export type OrderBucket="active"|"pending"|"completed";
const COMPLETED=new Set(["DELIVERED","RETURNED"]);
const PENDING=new Set(["SEARCHING","EXPIRED_NO_RIDER"]);
export function orderBucket(status:string):OrderBucket{
 if(COMPLETED.has(status)||status.startsWith("CANCELLED"))return "completed";
 if(PENDING.has(status))return "pending";
 return "active";
}
export function bucketCounts<T extends {status:string}>(orders:T[]){
 const c={active:0,pending:0,completed:0}; for(const o of orders)c[orderBucket(o.status)]++; return c;
}
export const TRACKING_STAGES=["Booking confirmed","Rider assigned","Rider heading to pickup","Package collected","Rider heading to destination","Package delivered"];
export function trackingStageIndex(status:string):number{
 const m:Record<string,number>={SEARCHING:0,ASSIGNED:1,ARRIVING_PICKUP:2,PICKED_UP:3,EN_ROUTE:4,ARRIVING_DROPOFF:4,UNABLE_TO_DELIVER:4,RETURNING:4,DELIVERED:5,RETURNED:5};
 return m[status]??0;
}
export function quickBookingPath(pickup:string,dropoff:string,category:string){
 const q=new URLSearchParams({pickup,dropoff,category}); return `/book?${q.toString()}`;
}
