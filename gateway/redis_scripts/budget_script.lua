-- budget_script.lua
-- Atomic Lua script for reserving budget and reconciling costs.
-- 
-- KEYS[1]: The budget usage key (e.g., 'usage:team_id:YYYY-MM')
-- ARGV[1]: Action ('RESERVE' or 'RECONCILE')
-- ARGV[2]: Amount to add/subtract (Estimated cost for RESERVE, Cost Difference for RECONCILE)
-- KEYS[2]: Configured tenant limit (RESERVE only)
-- KEYS[3]: Recovered monthly availability (CHECK only)

local usage_key = KEYS[1]
local action = ARGV[1]

if action == 'CHECK' or action == 'RESERVE' then
    local estimated_cost = tonumber(ARGV[2])
    local configured_limit = redis.call('GET', KEYS[2])
    if action == "CHECK" and not configured_limit and KEYS[3] then
        local recovered = tonumber(redis.call('GET', KEYS[3]) or "")
        -- A missing or restrictive snapshot needs a fresh DynamoDB read.
        if recovered and recovered >= estimated_cost then return 1 end
        return -2
    end
    local budget_limit = tonumber(configured_limit or "")
    if not budget_limit or budget_limit ~= budget_limit or budget_limit < 0 or budget_limit == math.huge then
        return -1
    end
    
    -- Get current usage, default to 0 if it doesn't exist
    local current_usage = tonumber(redis.call('GET', usage_key) or "0")
    
    -- Check if reservation exceeds budget
    if (current_usage + estimated_cost) > budget_limit then
        -- Return 0 to indicate rejection (over budget)
        return 0
    end
    
    if action == "CHECK" then return 1 end
    -- Atomically increment the usage by the estimated cost
    redis.call('INCRBYFLOAT', usage_key, estimated_cost)
    -- Return 1 to indicate success (reservation granted)
    return 1

elseif action == 'RECONCILE' then
    -- Amount = actual_cost - estimated_cost
    -- If actual cost was lower, difference is negative. If higher, positive.
    local cost_difference = tonumber(ARGV[2])
    
    -- Atomically adjust the usage
    local new_usage = tonumber(redis.call('INCRBYFLOAT', usage_key, cost_difference))
    
    -- Sanity check: prevent usage from going below 0 in edge cases
    if new_usage < 0 then
        redis.call('SET', usage_key, 0)
    end
    
    return 1
else
    return redis.error_reply("Invalid action specified. Must be RESERVE or RECONCILE.")
end
