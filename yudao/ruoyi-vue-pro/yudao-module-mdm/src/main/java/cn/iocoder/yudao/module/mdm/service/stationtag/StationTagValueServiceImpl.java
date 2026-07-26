package cn.iocoder.yudao.module.mdm.service.stationtag;

import cn.iocoder.yudao.module.mdm.controller.admin.stationtagvalue.vo.StationTagValueBatchSaveReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.stationtagvalue.vo.StationTagValueItemVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.stationtag.StationTagCategoryDO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.stationtag.StationTagDefineDO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.stationtag.StationTagValueDO;
import cn.iocoder.yudao.module.mdm.dal.mysql.stationtag.StationTagCategoryMapper;
import cn.iocoder.yudao.module.mdm.dal.mysql.stationtag.StationTagDefineMapper;
import cn.iocoder.yudao.module.mdm.dal.mysql.stationtag.StationTagValueMapper;
import jakarta.annotation.Resource;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.validation.annotation.Validated;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;

@Service
@Validated
public class StationTagValueServiceImpl implements StationTagValueService {

    @Resource
    private StationTagValueMapper stationTagValueMapper;

    @Resource
    private StationTagDefineMapper stationTagDefineMapper;

    @Resource
    private StationTagCategoryMapper stationTagCategoryMapper;

    @Override
    public List<StationTagValueItemVO> getTagValueListByStation(String stationCode) {
        // 1. 获取所有启用的标签定义
        List<StationTagDefineDO> defines = stationTagDefineMapper.selectListByStatus(1);
        // 2. 获取该油站的所有标签值
        List<StationTagValueDO> values = stationTagValueMapper.selectListByStationCode(stationCode);
        Map<Long, String> valueMap = values.stream()
                .collect(Collectors.toMap(StationTagValueDO::getTagId, StationTagValueDO::getTagValue, (a, b) -> b));
        // 3. 获取所有分类信息
        List<StationTagCategoryDO> categories = stationTagCategoryMapper.selectList();
        Map<Long, String> categoryNameMap = categories.stream()
                .collect(Collectors.toMap(StationTagCategoryDO::getId, StationTagCategoryDO::getName));
        // 4. 组装返回
        List<StationTagValueItemVO> result = new ArrayList<>();
        for (StationTagDefineDO define : defines) {
            StationTagValueItemVO item = new StationTagValueItemVO();
            item.setTagId(define.getId());
            item.setTagKey(define.getTagKey());
            item.setTagName(define.getTagName());
            item.setDataType(define.getDataType());
            item.setEnumOptions(define.getEnumOptions());
            item.setUnit(define.getUnit());
            item.setTagValue(valueMap.get(define.getId()));
            item.setCategoryId(define.getCategoryId());
            item.setCategoryName(categoryNameMap.get(define.getCategoryId()));
            result.add(item);
        }
        return result;
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public void batchSaveTagValues(StationTagValueBatchSaveReqVO reqVO) {
        String stationCode = reqVO.getStationCode();
        // 1. 删除该油站的旧标签值
        stationTagValueMapper.deleteByStationCode(stationCode);
        // 2. 批量插入新标签值
        List<StationTagValueDO> insertList = reqVO.getTags().stream()
                .map(tag -> {
                    StationTagValueDO valueDO = new StationTagValueDO();
                    valueDO.setStationCode(stationCode);
                    valueDO.setTagId(tag.getTagId());
                    valueDO.setTagValue(tag.getTagValue());
                    return valueDO;
                })
                .collect(Collectors.toList());
        stationTagValueMapper.insertBatch(insertList);
    }

}
