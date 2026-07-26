package cn.iocoder.yudao.module.mdm.dal.mysql.stationtag;

import cn.iocoder.yudao.framework.mybatis.core.mapper.BaseMapperX;
import cn.iocoder.yudao.module.mdm.dal.dataobject.stationtag.StationTagValueDO;
import org.apache.ibatis.annotations.Mapper;

import java.util.List;

@Mapper
public interface StationTagValueMapper extends BaseMapperX<StationTagValueDO> {

    default List<StationTagValueDO> selectListByStationCode(String stationCode) {
        return selectList(StationTagValueDO::getStationCode, stationCode);
    }

    default void deleteByStationCode(String stationCode) {
        delete(StationTagValueDO::getStationCode, stationCode);
    }

}
