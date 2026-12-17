-- One hash per provider and resolved model. Redis time keeps replicas aligned.
local key = KEYS[1]
local action, token = ARGV[1], ARGV[2]
local clock = redis.call('TIME')
local now = clock[1] * 1000 + math.floor(clock[2] / 1000)
local epoch = redis.call('HGET', key, 'epoch')
local until_ms = tonumber(redis.call('HGET', key, 'until_ms') or '0')
local probe = redis.call('HGET', key, 'probe')
local retry_ms = tonumber(ARGV[6]) or 0
local cooldown_ms = math.max(tonumber(ARGV[4]), retry_ms)

if action == 'acquire' then
    if until_ms > now then return 'blocked' end
    if until_ms > 0 then
        redis.call('HSET', key, 'probe', token, 'until_ms', now + tonumber(ARGV[5]))
        return 'probe'
    end
    if not epoch then
        epoch = token
        redis.call('HSET', key, 'epoch', epoch)
    end
    return epoch
end

if probe then
    if probe ~= token or now >= until_ms then return 0 end
    redis.call('HDEL', key, 'probe')
    if action == 'success' then
        redis.call('DEL', key)
    else
        local cooldown = action == 'release' and 0 or cooldown_ms
        redis.call('HSET', key, 'until_ms', now + cooldown)
    end
    return 1
end

if epoch ~= token or until_ms > 0 then return 0 end
if action == 'failure' then
    local start = tonumber(redis.call('HGET', key, 'start') or '0')
    if now - start >= tonumber(ARGV[3]) then
        redis.call('HSET', key, 'start', now, 'failures', 0)
    end
    if redis.call('HINCRBY', key, 'failures', 1) >= 3 or retry_ms > 0 then
        redis.call('HSET', key, 'until_ms', now + cooldown_ms)
    end
end
return 1
