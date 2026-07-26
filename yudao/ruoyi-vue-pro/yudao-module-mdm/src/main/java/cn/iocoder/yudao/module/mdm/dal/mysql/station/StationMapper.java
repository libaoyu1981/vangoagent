package cn.iocoder.yudao.module.mdm.dal.mysql.station;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.mybatis.core.mapper.BaseMapperX;
import cn.iocoder.yudao.framework.mybatis.core.query.LambdaQueryWrapperX;
import cn.iocoder.yudao.module.mdm.controller.admin.station.vo.StationPageReqVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.station.StationDO;
import org.apache.ibatis.annotations.Mapper;

@Mapper
public interface StationMapper extends BaseMapperX<StationDO> {

    default PageResult<StationDO> selectPage(StationPageReqVO reqVO) {
        return selectPage(reqVO, new LambdaQueryWrapperX<StationDO>()
                .likeIfPresent(StationDO::getStationCode, reqVO.getStationCode())
                .likeIfPresent(StationDO::getFullName, reqVO.getFullName())
                .eqIfPresent(StationDO::getAreaCode, reqVO.getAreaCode())
                .eqIfPresent(StationDO::getStationType, reqVO.getStationType())
                .eqIfPresent(StationDO::getStatus, reqVO.getStatus())
                .betweenIfPresent(StationDO::getCreateTime, reqVO.getCreateTime())
                .orderByDesc(StationDO::getId));
    }

    default StationDO selectByStationCode(String stationCode) {
        return selectOne(StationDO::getStationCode, stationCode);
    }

}
