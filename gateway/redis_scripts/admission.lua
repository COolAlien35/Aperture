-- Reserve rate and concurrency capacity as one operation. All keys are tenant-scoped
-- and share one cluster hash slot. Rate attempts expire independently of leases.
local action = ARGV[1]
local request_id = ARGV[2]
if action == 'release' then
    redis.call('ZREM', KEYS[3], request_id)
    redis.call('ZREM', KEYS[4], request_id)
    return {1, 0}
end

local time = redis.call('TIME')
local now = time[1] * 1000 + math.floor(time[2] / 1000)
local window = 60000
local lease = tonumber(ARGV[7])

for index = 1, 4 do
    local through = now
    if index <= 2 then
        through = now - window
    end
    redis.call('ZREMRANGEBYSCORE', KEYS[index], '-inf', through)
    if redis.call('ZCARD', KEYS[index]) >= tonumber(ARGV[index + 2]) then
        if index > 2 then
            return {3, 1}
        end
        local oldest = redis.call('ZRANGE', KEYS[index], 0, 0, 'WITHSCORES')
        return {2, math.max(1, math.ceil((oldest[2] + window - now) / 1000))}
    end
end

for index = 1, 4 do
    local score, retention = now, window
    if index > 2 then
        score, retention = now + lease, lease
    end
    redis.call('ZADD', KEYS[index], score, request_id)
    redis.call('PEXPIRE', KEYS[index], retention)
end
return {1, 0}
